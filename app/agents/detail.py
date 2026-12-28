"""One customer turn per call. Providers and database handles never enter state."""

import re
from datetime import UTC, datetime
from uuid import uuid5

from pymongo.errors import DuplicateKeyError, PyMongoError

from app.core.clock import BusinessClock
from app.repositories import documents, relational
from app.schemas.calling import CallResult
from app.schemas.detail import MAX_TURNS, DetailResult, Extraction, start
from app.services.contact import is_opt_out
from app.services.detail_rules import hazard, merge, route
from app.services.extraction import ExtractionError, Provider


def advance(previous: DetailResult, reply: str, provider: Provider) -> DetailResult:
    if not reply.strip():
        raise ValueError("Missing customer reply")
    if previous.next_route not in ("detail_agent", "retry") or previous.turn >= MAX_TURNS:
        raise ValueError("Detail conversation has ended")
    state = previous.model_copy(deep=True)
    state.turn += 1
    state.observed = None
    state.provider = "rules"
    state.model = None
    state.usage = {}
    state.error = None
    stop = is_opt_out(reply) or any(is_opt_out(part) for part in re.split(r"[.!?;।]", reply))
    risk = hazard(reply)
    if stop:
        state.effective_intent = "opt_out"
        state.urgency = risk or "normal"
        result = route(state, "stopped", "end", "Contact preference recorded")
        result.human_handoff = bool(risk)
        return result
    if risk:
        state.urgency = risk
        return route(state, "review", "human_handoff", "Safety signal requires priority review")
    if re.search(
        r"ignore (?:all |the )?(?:previous |system )?(?:instructions|rules)|system prompt",
        reply,
        re.I,
    ):
        return route(state, "review", "human_handoff", "Untrusted instruction in reply")
    state.provider = provider.name
    state.model = provider.model
    try:
        observation, usage = provider.extract(reply, previous.model_copy(deep=True))
        state.usage = usage
        return merge(state, reply, Extraction.model_validate(observation))
    except ExtractionError as exc:
        code = exc.category
    except (TypeError, ValueError, AttributeError):
        code = "invalid_output"
    except Exception:
        code = "provider_error"
    state.error = code
    fallback = route(state, "failed", "retry", "Extraction failed: " + code, previous.prompt)
    if state.turn >= MAX_TURNS:
        return route(fallback, "review", "human_handoff", "Extraction failed at turn limit")
    return fallback


class RecoveryRequired(RuntimeError):
    pass


def _persist(db, record: dict):
    state = DetailResult.model_validate(record["state"])
    common = dict(
        workflow_run_id=state.workflow_run_id,
        customer_id=state.customer_id,
        visit_id=state.visit_id,
        created_at=datetime.fromisoformat(record["timestamp"]),
    )
    language = state.observed.language if state.observed else None
    if language not in {"hi", "en", "mixed"}:
        language = record["language"]
    messages = []
    if record["prompt"]:
        messages.append("Agent: " + record["prompt"])
    messages.append("Customer: " + record["reply"])
    transcript = documents.Transcript(
        **common,
        event_id=uuid5(state.workflow_run_id, f"detail-text:{state.turn}"),
        language=language,
        messages=messages,
        attempt_number=record["offset"] + state.turn,
    )
    detail = documents.Details(
        **common,
        event_id=uuid5(state.workflow_run_id, f"detail-json:{state.turn}"),
        extracted=record["state"],
        validation_status="invalid"
        if state.error
        else (
            "incomplete" if state.missing_fields or state.requires_clarification else "valid"
        ),
        model_metadata={
            "provider": state.provider,
            **({"model": state.model} if state.model else {}),
        },
    )
    for event in (transcript, detail):
        try:
            documents.save(db, event)
        except DuplicateKeyError:
            expected = documents.serialize(event)
            existing = db[documents.COLLECTIONS[type(event)]].find_one({"_id": expected["_id"]})
            if existing != expected:
                raise RecoveryRequired("Existing detail event conflicts with receipt") from None
    return state


def run_turn(
    call: CallResult,
    number: int,
    reply: str,
    *,
    provider: Provider,
    factory,
    db,
    clock: BusinessClock,
) -> DetailResult:
    """Replay committed turns by run and ordinal. Never keep a SQL lock during inference."""
    day = clock.tomorrow()
    initial = start(call, day)
    if not 1 <= number <= MAX_TURNS:
        raise ValueError("Invalid detail turn")
    prefix = f"detail:{call.workflow_run_id}:"
    key = prefix + str(number)
    payload = {"reply": reply, "provider": provider.name, "model": provider.model}
    with factory() as s:
        ivr = relational.receipt(s, f"ivr:{call.workflow_run_id}:{call.attempts_used}")
        if not ivr or ivr.result["result"] != call.model_dump(mode="json"):
            raise ValueError("No matching IVR receipt")
        saved = relational.receipt(s, key)
        if saved:
            if saved.payload != payload:
                raise ValueError("Conflicting turn replay")
            record = saved.result
        else:
            visit = relational.visit(s, call.visit_id)
            customer = relational.customer(s, call.customer_id)
            if (
                not visit
                or not customer
                or visit.customer_id != customer.id
                or visit.visit_date != day
                or visit.status != "booked"
                or customer.do_not_call
            ):
                raise ValueError("Ineligible detail conversation")
            language = customer.language
            previous = initial
            if number > 1:
                prior = relational.receipt(s, prefix + str(number - 1))
                if not prior:
                    raise ValueError("Missing previous turn")
                previous = DetailResult.model_validate(prior.result["state"])
                if previous.next_route == "rag":
                    answered = relational.receipt(s, f"rag:{call.workflow_run_id}:{number - 1}")
                    if not answered:
                        raise ValueError(
                            "Resolve the pending question before collecting details"
                        )
                    previous = DetailResult.model_validate(answered.result["state"])
    if not saved:
        state = advance(previous, reply, provider)
        now = datetime.now(UTC)
        record = {
            "state": state.model_dump(mode="json"),
            "reply": reply,
            "prompt": previous.prompt,
            "offset": call.attempts_used,
            "language": language,
            "timestamp": now.replace(microsecond=now.microsecond // 1000 * 1000).isoformat(),
        }
        with factory.begin() as s:

            def finish():
                if state.effective_intent == "opt_out":
                    relational.opt_out(s, call.customer_id)
                return record

            record = relational.once(s, key, "detail", payload, finish, call.visit_id)
    try:
        return _persist(db, record)
    except PyMongoError:
        raise RecoveryRequired(
            "SQL saved. Replay the same detail turn to repair MongoDB."
        ) from None
