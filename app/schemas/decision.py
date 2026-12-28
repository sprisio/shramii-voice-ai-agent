"""Only recorded upstream state and explicit operator actions cross this boundary."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.rag.workflow import RagTurn
from app.schemas.calling import CallResult
from app.schemas.detail import DetailResult


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)


class Request(Contract):
    call: CallResult
    detail: DetailResult | None = None
    rag: RagTurn | None = None


class Resolution(Contract):
    operation_id: UUID
    case_id: UUID
    operator: str
    reason: str = Field(max_length=180, pattern=r"^[^\r\n]+$")
    action: Literal["accept", "decline", "no_response", "reviewed"]
    approved_slot: Literal[9, 11, 14, 16] | None = None
    customer_reply: str | None = None

    @model_validator(mode="after")
    def selection(self):
        if self.action == "accept":
            if not self.approved_slot or not self.customer_reply:
                raise ValueError("Specific customer approval required")
        elif self.approved_slot is not None:
            raise ValueError("Unexpected selection")
        return self


class Position(Contract):
    technician: str
    slot: int
    assignment_id: UUID
    source: str


class Outcome(Contract):
    decision_id: UUID
    workflow_run_id: UUID
    visit_id: str
    customer_id: str
    day: date
    created_at: datetime
    version: int
    decision_type: Literal[
        "confirm",
        "cancel",
        "move",
        "hold",
        "follow_up",
        "suppress",
        "alternatives",
        "review",
        "allocate",
        "unchanged",
        "resolve",
    ]
    reason_code: str
    reason: str = Field(pattern=r"^[^\r\n]+$")
    priority: Literal["normal", "urgent"] = "normal"
    original: Position | None = None
    resulting: Position | None = None
    alternatives: list[int] = Field(default_factory=list)
    booking_changed: bool = False
    contact_suppressed: bool = False
    follow_up: bool = False
    case_id: UUID | None = None
    review_required: bool = False
    next_route: Literal["end", "human_handoff", "retry"] = "end"
    processing_status: Literal["complete", "publication_pending"] = "complete"
    replayed: bool = False
    context: dict = Field(default_factory=dict)
