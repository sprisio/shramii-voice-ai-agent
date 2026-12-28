"""Pure policy. No database writes or provider calls."""

import re
from datetime import date

from app.schemas.decision import Request
from app.services.detail_rules import slot_for


def policy(request: Request, day: date, slot: int, suppressed: bool) -> tuple[str, str]:
    c = request.call
    d = request.rag.state if request.rag else request.detail
    if d and d.urgency != "normal":
        return "review", "safety"
    if suppressed or c.contact_suppressed or (d and d.effective_intent == "opt_out"):
        return "suppress", "no_contact"
    if c.requires_follow_up:
        return "follow_up", c.call_status
    if c.call_status == "cancellation_requested" and not d:
        return "cancel", "explicit_cancellation"
    if not d:
        return "review", "missing_details"
    if request.rag and not request.rag.result.answer_supported:
        result = request.rag.result
        if result.status == "technical_failure":
            return "review", "technical"
        return "review", "pricing" if result.reason == "unknown_repair" else "question"
    if d.error:
        return "review", "technical"
    if d.effective_intent == "unavailable":
        return "review", "unavailable"
    f = d.collected
    if d.business_date != day or (
        f.requested_date
        and f.requested_date.casefold() not in {"kal", "कल", "tomorrow", day.isoformat()}
    ):
        return "review", "wrong_date"
    if d.customer_question:
        return "review", "question"
    if (
        d.status != "ready"
        or d.next_route != "decision_agent"
        or d.requires_clarification
        or d.human_handoff
        or (d.observed and d.observed.ambiguous)
    ):
        return "review", "unclear"
    if d.effective_intent == "cancel":
        return "cancel", "explicit_cancellation"
    if d.missing_fields or not all((f.problem, f.landmark, f.preferred_slot)):
        return "review", "missing_details"
    if d.effective_intent not in {"confirm", "reschedule"} or not approved(
        f.preferred_time_text or "", f.preferred_slot
    ):
        return "review", "approval"
    if f.preferred_slot == slot:
        return ("confirm", "same_window" if d.effective_intent == "reschedule" else "complete")
    if d.effective_intent != "reschedule":
        return "review", "approval"
    return "move", "approved_move"


def approved(text: str, slot: int) -> bool:
    return slot_for(text) == slot and not re.search(
        r"\b(no|not|cannot|never|avoid|except|don't|can't|nahi)\b|नहीं|\?", text, re.I
    )


REASONS = {
    "no_contact": "Routine contact suppressed, reservation retained",
    "invalid_exhausted": "Invalid keypad attempts exhausted, follow-up needed",
    "no_answer_exhausted": "No answer after retries, follow-up needed",
    "safety": "Appliance safety concern requires urgent manual review before dispatch",
    "pricing": "Final repair price unknown before diagnosis, support review required",
    "question": "Unresolved customer question requires support",
    "technical": "Processing failed, manual verification required",
    "unavailable": "Customer unavailable without a clear cancellation or new time",
    "wrong_date": "Requested date outside the approved business day",
    "unclear": "Clarification unresolved, keeping original appointment",
    "missing_details": "Required visit information incomplete",
    "approval": "Explicit approval for a change is missing",
    "explicit_cancellation": "Explicit cancellation released the reserved position",
    "complete": "Confirmed with complete details in the reserved window",
    "same_window": "Selected window already reserved, assignment retained",
    "approved_move": "Approved window available, moved atomically",
    "inactive": "Assigned technician inactive, manual review required",
    "mismatch": "Reported appliance differs from the booked appliance",
    "full": "Requested window full, original retained pending approval",
    "fifo": "Earliest eligible waiting customer approved this released window",
    "decline": "Alternatives declined, original reservation retained",
    "no_response": "No response to alternatives, original held for review",
    "reviewed": "Human review recorded without modifying the reservation",
    "stale_offer": "Approved alternative no longer available, original retained",
}
