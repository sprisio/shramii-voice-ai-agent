"""Only these serializable values need to cross a future graph boundary."""

from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

Intent = Literal["confirm", "cancel", "reschedule", "invalid", "no_answer", "opt_out"]
Route = Literal["detail_agent", "decision_agent", "end"]


class CallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    workflow_run_id: UUID = Field(default_factory=uuid4)
    visit_id: str = Field(pattern=r"^\S+$")
    customer_id: str | None = Field(default=None, pattern=r"^\S+$")

    @field_validator("workflow_run_id")
    @classmethod
    def nonzero(cls, value: UUID) -> UUID:
        if not value.int:
            raise ValueError("A nonzero workflow UUID is required")
        return value


class CallResult(CallRequest):
    customer_id: str = Field(pattern=r"^\S+$")
    call_status: Literal[
        "confirmation_received",
        "cancellation_requested",
        "reschedule_requested",
        "invalid_exhausted",
        "no_answer_exhausted",
        "opted_out",
        "suppressed",
    ]
    normalized_intent: Intent | None
    attempts_used: int = Field(ge=0, le=2)
    final_response: str | None
    next_route: Route
    requires_follow_up: bool = False
    contact_suppressed: bool = False
    reason: str = Field(min_length=1)
