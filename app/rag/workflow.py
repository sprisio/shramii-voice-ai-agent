"""Resolve a persisted detail question once, then return a serializable continuation."""

from datetime import UTC, datetime
from uuid import uuid5

from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.agents.detail import RecoveryRequired
from app.core.clock import BusinessClock
from app.rag.answer import Answer, ask, decline
from app.rag.evidence import language
from app.rag.index import Search
from app.repositories import documents, relational
from app.schemas.detail import DetailResult
from app.services.contact import is_opt_out
from app.services.detail_rules import follow_up, hazard, route
from app.services.extraction import Gemini


class RagTurn(BaseModel):
    state: DetailResult
    result: Answer
    created_at: datetime


def continuation(original: DetailResult, answer: Answer) -> DetailResult:
    state = original.model_copy(deep=True)
    if not answer.answer_supported:
        return route(state, "review", "human_handoff", answer.reason)
    state.customer_question = None
    requested = state.collected.requested_date
    if requested and requested.casefold() not in {
        "tomorrow",
        "कल",
        "kal",
        str(state.business_date),
    }:
        return route(state, "review", "human_handoff", "Date outside supported visit day")
    if state.observed and state.observed.ambiguous:
        return follow_up(state, "conflict", answer.language)
    if state.effective_intent == "unavailable":
        return follow_up(state, "availability", answer.language)
    if state.collected.preferred_time_text and not state.collected.preferred_slot:
        return follow_up(state, "time", answer.language)
    if state.missing_fields:
        return follow_up(state, None, answer.language)
    return route(state, "ready", "decision_agent", "Question answered, capacity unchecked")


def _publish(db, turn: RagTurn):
    state = turn.state
    event = documents.Retrieval(
        event_id=uuid5(state.workflow_run_id, f"rag:{state.turn}"),
        workflow_run_id=state.workflow_run_id,
        visit_id=state.visit_id,
        customer_id=state.customer_id,
        created_at=turn.created_at,
        turn=state.turn,
        result=turn.result.model_dump(mode="json"),
    )
    try:
        documents.save(db, event)
    except DuplicateKeyError:
        if db.retrieval_events.find_one({"_id": str(event.event_id)}) != documents.serialize(
            event
        ):
            raise RecoveryRequired("Conflicting retrieval record") from None


def resolve(
    state: DetailResult,
    *,
    factory,
    db,
    search: Search,
    gemini: Gemini | None = None,
    clock: BusinessClock | None = None,
) -> RagTurn:
    clock = clock or BusinessClock()
    question = state.customer_question
    if (
        state.next_route != "rag"
        or state.status != "question"
        or not question
        or state.urgency != "normal"
        or state.effective_intent == "opt_out"
        or is_opt_out(question)
        or hazard(question)
    ):
        raise ValueError("Expected an ordinary detail question")
    run = state.workflow_run_id
    key = f"rag:{run}:{state.turn}"
    payload = {
        "question": question,
        "mode": "gemini" if gemini else "local",
        "model": gemini.model if gemini else None,
    }
    with factory() as s:
        detail = relational.receipt(s, f"detail:{run}:{state.turn}")
        if not detail or detail.result["state"] != state.model_dump(mode="json"):
            raise ValueError("No matching detail receipt")
        saved = relational.receipt(s, key)
        if saved:
            if saved.payload != payload:
                raise ValueError("Conflicting RAG replay")
            record = saved.result
        else:
            customer = relational.customer(s, state.customer_id)
            visit = relational.visit(s, state.visit_id)
            if (
                not customer
                or customer.do_not_call
                or not visit
                or visit.customer_id != customer.id
                or visit.status != "booked"
                or visit.visit_date != state.business_date
                or visit.visit_date != clock.tomorrow()
            ):
                raise ValueError("Ineligible contact")
            context = state.collected.appliance or visit.appliance
            earlier = [
                r.payload["question"]
                for i in range(1, state.turn)
                if (r := relational.receipt(s, f"rag:{run}:{i}"))
            ]
    if not saved:
        lang = language(question)
        if len(earlier) >= 2 or question in earlier:
            answer = decline(question, lang, "question_limit", status="limit")
        else:
            answer = ask(search, question, context=context, lang=lang, gemini=gemini)
        now = clock.now().astimezone(UTC)
        turn = RagTurn(
            state=continuation(state, answer),
            result=answer,
            created_at=now.replace(microsecond=now.microsecond // 1000 * 1000),
        )
        with factory.begin() as s:
            record = relational.once(
                s, key, "rag", payload, lambda: turn.model_dump(mode="json"), state.visit_id
            )
    turn = RagTurn.model_validate(record)
    try:
        _publish(db, turn)
    except PyMongoError:
        raise RecoveryRequired("SQL saved. Replay RAG to restore MongoDB.") from None
    return turn
