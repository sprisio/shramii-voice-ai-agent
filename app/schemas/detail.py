"""Model observations and application-owned state are distinct contracts."""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.calling import CallResult

Intent = Literal[
    "confirm",
    "cancel",
    "reschedule",
    "unavailable",
    "question",
    "opt_out",
    "unclear",
    "provide_details",
]
Language = Literal["en", "hi", "mixed", "unknown"]
Urgency = Literal["normal", "uncertain", "urgent"]
MAX_TURNS = 8


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)
    intent: Intent
    language: Language
    urgency: Urgency
    appliance: str | None = None
    problem: str | None = None
    landmark: str | None = None
    preferred_time_text: str | None = None
    requested_date: str | None = None
    customer_question: str | None = None
    correction: bool = False
    ambiguous: bool = False
    evidence: str | None = None


class Collected(BaseModel):
    appliance: str | None = None
    problem: str | None = None
    landmark: str | None = None
    preferred_time_text: str | None = None
    preferred_slot: int | None = None
    requested_date: str | None = None


class DetailResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow_run_id: UUID
    visit_id: str
    customer_id: str
    initial_intent: Literal["confirm", "reschedule"]
    effective_intent: Intent
    business_date: date
    turn: int = Field(ge=0, le=MAX_TURNS)
    clarifications: int = Field(default=0, ge=0, le=1)
    collected: Collected = Field(default_factory=Collected)
    observed: Extraction | None = None
    missing_fields: list[str] = Field(
        default_factory=lambda: ["problem", "landmark", "preferred_slot"]
    )
    status: Literal[
        "collecting", "clarify", "ready", "review", "question", "stopped", "failed"
    ] = "collecting"
    next_route: Literal[
        "detail_agent", "decision_agent", "human_handoff", "rag", "end", "retry"
    ] = "detail_agent"
    reason: str = "Collect repair details"
    urgency: Urgency = "normal"
    customer_question: str | None = None
    prompt: str | None = (
        "What is the appliance problem, a nearby landmark and your preferred time window?"
    )
    provider: str = "none"
    model: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)
    error: str | None = None

    human_handoff: bool = False
    requires_clarification: bool = False


def start(call: CallResult, day: date) -> DetailResult:
    expected = {"confirm": "confirmation_received", "reschedule": "reschedule_requested"}
    if (
        call.next_route != "detail_agent"
        or call.contact_suppressed
        or not call.attempts_used
        or expected.get(call.normalized_intent) != call.call_status
        or call.requires_follow_up
    ):
        raise ValueError("Expected a confirmed or rescheduling IVR result")
    return DetailResult(
        workflow_run_id=call.workflow_run_id,
        visit_id=call.visit_id,
        customer_id=call.customer_id,
        initial_intent=call.normalized_intent,
        effective_intent=call.normalized_intent,
        business_date=day,
        turn=0,
    )
