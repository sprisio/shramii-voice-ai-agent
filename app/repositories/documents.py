"""Typed MongoDB events. Use strings for cross-store UUIDs and references."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue
from pymongo import DESCENDING
from pymongo.database import Database
from pymongo.errors import CollectionInvalid


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", str_min_length=1)
    event_id: UUID
    workflow_run_id: UUID
    visit_id: str
    customer_id: str
    created_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class Transcript(Event):
    attempt_number: int = Field(gt=0)
    language: Literal["hi", "en", "mixed"]
    messages: list[str] = Field(min_length=1)


class Details(Event):
    extracted: dict[str, JsonValue]
    validation_status: Literal["valid", "invalid", "incomplete"]
    model_metadata: dict[str, str] = Field(default_factory=dict)


class Decision(Event):
    context: dict[str, JsonValue] = Field(default_factory=dict)
    decision: str
    reason: str
    priority: Literal["normal", "urgent"]
    human_handoff: bool


class Handoff(Event):
    context: dict[str, JsonValue] = Field(default_factory=dict)
    history: list[dict[str, JsonValue]] = Field(default_factory=list)
    category: str
    reason: str
    priority: Literal["normal", "urgent"]
    resolution_status: Literal["pending", "resolved"] = "pending"
    resolved_at: AwareDatetime | None = None


class Retrieval(Event):
    turn: int = Field(gt=0)
    result: dict[str, JsonValue]


COLLECTIONS = {
    Transcript: "call_transcripts",
    Details: "extracted_details",
    Decision: "decision_logs",
    Handoff: "handoff_events",
    Retrieval: "retrieval_events",
}


def initialize(db: Database):
    for name in COLLECTIONS.values():
        try:
            db.create_collection(name)
        except CollectionInvalid:
            if name not in db.list_collection_names():
                raise
        for key in ("workflow_run_id", "visit_id"):
            db[name].create_index([(key, 1), ("created_at", DESCENDING)])
    db.decision_logs.create_index([("human_handoff", 1), ("created_at", DESCENDING)])
    db.handoff_events.create_index([("resolution_status", 1), ("created_at", DESCENDING)])


def serialize(event: Event) -> dict:
    doc = event.model_dump()
    doc["_id"] = str(doc.pop("event_id"))
    doc["workflow_run_id"] = str(event.workflow_run_id)
    return doc


def save(db: Database, event: Event):
    db[COLLECTIONS[type(event)]].insert_one(serialize(event))


def records(
    db: Database, kind: type[Event], *, run: UUID | None = None, visit: str | None = None
):
    query = {}
    if run is not None:
        query["workflow_run_id"] = str(run)
    if visit is not None:
        query["visit_id"] = visit
    if kind is Transcript and run is not None:
        return list(db.call_transcripts.find(query).sort("attempt_number", 1))
    return list(db[COLLECTIONS[kind]].find(query).sort("created_at", DESCENDING))


def human_cases(db: Database):
    fields = ("visit_id", "workflow_run_id", "reason", "priority", "resolution_status")
    return list(
        db.handoff_events.find(
            {"resolution_status": {"$in": ["pending", "resolved"]}},
            {"_id": 0, **dict.fromkeys(fields, 1)},
        ).sort("created_at", DESCENDING)
    )
