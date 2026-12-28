"""Public API contracts for the fictional simulator."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.graph.service import Summary

Text = Annotated[str, Field(min_length=1, max_length=800, pattern=r"\S")]
Ref = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class New(Body):
    visit_id: Ref
    workflow_run_id: UUID = Field(examples=["5103a704-dba8-48a4-8a1c-858d835478a4"])
    keys: list[Text | None] = Field(default_factory=list, max_length=2, examples=[["1"]])
    replies: list[Text] = Field(
        default_factory=list,
        max_length=8,
        examples=[["It leaks near City Mall. Come 09:00-11:00"]],
    )


class Customer(Body):
    token: Ref
    reply: Text | None


class Approval(Body):
    token: Ref
    case_id: UUID
    action: Literal["accept", "decline", "no_response"]
    slot: Literal[9, 11, 14, 16] | None = None
    reply: Text | None = None


class Review(Body):
    token: Ref
    case_id: UUID
    operator: Ref
    reason: str = Field(min_length=1, max_length=180, pattern=r"^[^\r\n]+$")


class Job(Body):
    operation_id: UUID


class Question(Body):
    question: Text = Field(examples=["What is the AC servicing charge?"])
    context: Literal["AC", "refrigerator", "washing machine", "microwave"] | None = None


class Evidence(BaseModel):
    id: str
    score: float


class Answer(BaseModel):
    question: str
    answer: str
    status: str
    supported: bool
    human_review: bool
    reason: str
    provider: str
    sources: list[str]
    hits: list[Evidence]


class Visit(BaseModel):
    suppressed: bool
    visit_id: str
    customer_id: str
    appliance: str
    status: str
    priority: str
    day: date


class Technician(BaseModel):
    id: str
    name: str


class Waiting(BaseModel):
    windows: list[int]
    status: str
    customer_id: str
    position: int
    appliance: str


class Case(BaseModel):
    customer_id: str
    created_at: datetime
    case_id: UUID
    visit_id: str
    workflow_run_id: UUID
    priority: str
    category: str
    reason: str
    resolution_status: str


class Result(Summary):
    stage: str
    next_action: str
    provider: str


class Conversation(BaseModel):
    messages: list[str]
    fields: dict


class Schedule(BaseModel):
    day: date
    positions: list[dict]
    metrics: dict[str, int | float]


class BatchReport(BaseModel):
    job: UUID
    status: str
    day: date
    total: int
    counts: dict[str, int]
    workflows: dict[str, UUID]
    metrics: dict[str, int | float]


class Stage(BaseModel):
    name: str
    kind: str
    status: str
    parent: int | None
    start: datetime
    end: datetime
    ms: float
    documents: list[str] | None = None
    usage_metadata: dict[str, int] | None = None
    attempt: int | None = None
    error: str | None = None


class Execution(BaseModel):
    workflow_run_id: UUID
    provider: str
    model: str | None
    visit: str | None
    submitted_run: UUID | None
    events: list[Stage]


class Trace(BaseModel):
    run: UUID
    status: str
    history: list[str]
    decision: str | None
    reason: str | None
    case_id: UUID | None
    sources: list[str]
    error: str | None
    executions: list[Execution]


class Reconciliation(BaseModel):
    job: UUID
    replayed: bool
    processing_status: str
    allocations: list[str]
    schedule: Schedule | None


class Ready(BaseModel):
    ready: bool
    checks: dict[str, bool]
    provider: str
    gemini_configured: bool
    tracing_configured: bool
    tracing_enabled: bool


class Error(BaseModel):
    error: str
    request_id: str
