"""Deterministic IVR. Each completed turn has an independent SQL commit."""

import logging
from datetime import date
from uuid import UUID

from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import BusinessClock
from app.core.config import Settings
from app.db.models import Assignment, Call, Customer, Visit
from app.repositories import documents, relational
from app.schemas.calling import CallRequest, CallResult, Intent
from app.services.contact import is_opt_out
from app.services.simulation import Interaction, Scripted, SimulationError

MENU = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
INVALID = "Invalid choice. Please press 1, 2 or 3."
logger = logging.getLogger("shramii.calling")


class CallFailure(RuntimeError):
    """Technical interruption. Retain the request UUID for inspection or repair."""


def interpret(raw: str | None) -> Intent:
    if raw is None:
        return "no_answer"
    if is_opt_out(raw):
        return "opt_out"
    return {"1": "confirm", "2": "cancel", "3": "reschedule"}.get(raw.strip(), "invalid")


def validate_target(
    request: CallRequest, visit: Visit | None, customer: Customer | None, day: date
) -> None:
    if visit is None:
        raise ValueError("Visit not found")
    if customer is None:
        raise ValueError("Customer not found")
    if (
        request.visit_id != visit.id
        or visit.customer_id != customer.id
        or request.customer_id not in (None, customer.id)
    ):
        raise ValueError("Customer does not match visit")
    if visit.status != "booked" or visit.visit_date != day:
        raise ValueError("Only tomorrow's booked visits are eligible")


def outcome(
    request: CallRequest, customer_id: str, number: int, intent: Intent | None, limit: int
) -> CallResult | None:
    """None as intent means suppressed. None as result means retry."""
    common = dict(
        workflow_run_id=request.workflow_run_id,
        visit_id=request.visit_id,
        customer_id=customer_id,
        attempts_used=number,
        normalized_intent=intent,
    )
    if intent is None:
        return CallResult(
            **common,
            call_status="suppressed",
            next_route="end",
            final_response=None,
            contact_suppressed=True,
            reason="Customer previously opted out",
        )
    if intent == "opt_out":
        return CallResult(
            **common,
            call_status="opted_out",
            next_route="end",
            final_response="We will stop calling you. Your appointment is unchanged.",
            contact_suppressed=True,
            reason="Customer requested no further calls",
        )
    if intent == "confirm":
        return CallResult(
            **common,
            call_status="confirmation_received",
            next_route="detail_agent",
            final_response="Thank you for confirming. We still need your visit details.",
            reason="Confirmation received, details pending",
        )
    if intent == "cancel":
        return CallResult(
            **common,
            call_status="cancellation_requested",
            next_route="decision_agent",
            final_response="Your cancellation request is recorded and pending review.",
            reason="Cancellation requested, booking unchanged",
        )
    if intent == "reschedule":
        return CallResult(
            **common,
            call_status="reschedule_requested",
            next_route="detail_agent",
            final_response="Rescheduling requested. We need your preferred time.",
            reason="New time requested, original booking retained",
        )
    if number < limit:
        return None
    silent = intent == "no_answer"
    return CallResult(
        **common,
        call_status="no_answer_exhausted" if silent else "invalid_exhausted",
        next_route="decision_agent",
        requires_follow_up=True,
        final_response=None if silent else INVALID + " We will flag this for follow-up.",
        reason="Attempt limit reached after " + ("no answer" if silent else "invalid input"),
    )


def _ask(adapter: Interaction, number: int) -> str | None:
    try:
        raw = adapter.ask(MENU, number)
    except SimulationError:
        raise
    except Exception as exc:
        raise CallFailure("Simulation interrupted before a response was available") from exc
    if raw is not None and not isinstance(raw, str):
        raise CallFailure("Invalid adapter response type")
    return raw


def _turn(
    s: Session, request: CallRequest, adapter: Interaction, number: int, limit: int, day: date
) -> dict:
    visit = relational.visit(s, request.visit_id)
    customer = relational.customer(s, visit.customer_id) if visit else None
    validate_target(request, visit, customer, day)
    assignment = s.scalar(
        select(Assignment.id).where(
            Assignment.visit_id == visit.id, Assignment.status == "active"
        )
    )
    if customer.do_not_call:
        result = outcome(request, customer.id, number - 1, None, limit)
        return {
            "result": result.model_dump(mode="json"),
            "event": None,
            "version": visit.version,
            "assignment": str(assignment),
        }

    raw = _ask(adapter, number)
    intent = interpret(raw)
    result = outcome(request, customer.id, number, intent, limit)
    if intent == "opt_out":
        relational.opt_out(s, customer.id)
    row = relational.append_attempt(
        s,
        request.visit_id,
        request.workflow_run_id,
        number,
        raw,
        intent,
        result.call_status if result else "retry",
    )
    reply = result.final_response if result else INVALID
    return {
        "result": result.model_dump(mode="json") if result else None,
        "event": str(row.id),
        "version": visit.version,
        "assignment": str(assignment),
        "language": customer.language,
        "customer": customer.id,
        "reply": reply if raw is not None else None,
    }


def _transcript(row: Call, turn: dict) -> documents.Transcript:
    if row.raw_key is None:
        messages = ["Event: No answer"]
    else:
        messages = [f"Agent: {MENU}", f"Customer: {row.raw_key}", f"Agent: {turn['reply']}"]
    return documents.Transcript(
        event_id=row.id,
        workflow_run_id=row.workflow_run_id,
        visit_id=row.visit_id,
        customer_id=turn["customer"],
        attempt_number=row.attempt_number,
        language=turn["language"],
        created_at=row.created_at,
        messages=messages,
    )


def _sync(db: Database, event: documents.Transcript):
    try:
        documents.save(db, event)
    except DuplicateKeyError:
        saved = db.call_transcripts.find_one({"_id": str(event.event_id)})
        expected = documents.serialize(event)
        # BSON timestamps have millisecond precision.
        stamp = event.created_at
        expected["created_at"] = stamp.replace(microsecond=stamp.microsecond // 1000 * 1000)
        if saved != expected:
            raise CallFailure("Existing transcript conflicts with committed attempt") from None


def run_call(
    request: CallRequest,
    adapter: Interaction,
    *,
    factory: sessionmaker,
    db: Database,
    settings: Settings,
    clock: BusinessClock | None = None,
) -> CallResult:
    day = (clock or BusinessClock(settings.business_timezone)).tomorrow()
    limit = settings.call_max_retries + 1
    payload = {**request.model_dump(mode="json"), "limit": limit}
    for number in range(1, limit + 1):
        key = f"ivr:{request.workflow_run_id}:{number}"
        try:
            with factory.begin() as s:
                fresh = False

                def interact(number: int = number) -> dict:
                    nonlocal fresh
                    fresh = True
                    return _turn(s, request, adapter, number, limit, day)

                turn = relational.once(s, key, "ivr", payload, interact, request.visit_id)
                event = None
                if turn["event"]:
                    row = s.get_one(Call, UUID(turn["event"]))
                    if (
                        not fresh
                        and isinstance(adapter, Scripted)
                        and (
                            len(adapter.responses) >= number
                            and adapter.responses[number - 1] != row.raw_key
                        )
                    ):
                        raise ValueError("Script conflicts with recorded attempt")
                    event = _transcript(row, turn)
        except SQLAlchemyError as exc:
            raise CallFailure(
                "SQL transaction failed. Inspect the run before retrying."
            ) from exc

        logger.info(
            "IVR step %d %s",
            number,
            "committed" if fresh else "replayed",
            extra={"run_id": str(request.workflow_run_id)},
        )
        if fresh and turn.get("reply"):
            try:
                adapter.tell(turn["reply"])
            except Exception as exc:
                raise CallFailure("Response committed but acknowledgement failed") from exc
        if event:
            try:
                _sync(db, event)
            except PyMongoError as exc:
                raise CallFailure(
                    "SQL committed. Replay this run to repair its transcript."
                ) from exc
        if turn["result"]:
            return CallResult.model_validate(turn["result"])
    raise CallFailure("Incomplete IVR history")
