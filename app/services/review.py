"""Idempotent projections. Only a successful publish returns a new case ID."""

from uuid import UUID

from pymongo.errors import DuplicateKeyError, PyMongoError

from app.repositories import documents as docs
from app.schemas.decision import Outcome


def case(db, case_id: UUID):
    return db.handoff_events.find_one({"_id": str(case_id)})


def pending(db, priority=None):
    query = {"resolution_status": "pending"}
    if priority:
        query["priority"] = priority
    return list(db.handoff_events.find(query).sort([("priority", -1), ("created_at", 1)]))


def _insert(db, event):
    try:
        docs.save(db, event)
    except DuplicateKeyError:
        expected = docs.serialize(event)
        row = db[docs.COLLECTIONS[type(event)]].find_one({"_id": expected["_id"]})
        for key in ("history", "resolved_at", "resolution_status"):
            expected.pop(key, None)
        if not row or any(row.get(k) != v for k, v in expected.items()):
            raise PyMongoError("Conflicting projection") from None


def publish(db, result: Outcome) -> Outcome:
    context = result.model_copy(update={"replayed": False}).model_dump(mode="json")
    common = dict(
        workflow_run_id=result.workflow_run_id,
        visit_id=result.visit_id,
        customer_id=result.customer_id,
        created_at=result.created_at,
        priority=result.priority,
        reason=result.reason,
        context=context,
    )
    try:
        if result.case_id:
            _insert(
                db, docs.Handoff(event_id=result.case_id, category=result.reason_code, **common)
            )
        _insert(
            db,
            docs.Decision(
                event_id=result.decision_id,
                decision=result.decision_type,
                human_handoff=result.review_required,
                **common,
            ),
        )
        resolution = result.context.get("resolution")
        if resolution:
            entry = dict(
                **resolution,
                decision_id=str(result.decision_id),
                at=result.created_at.isoformat(),
                outcome=result.reason_code,
            )
            change = {"$addToSet": {"history": entry}}
            if not result.review_required:
                change["$set"] = {
                    "resolution_status": "resolved",
                    "resolved_at": result.created_at,
                }
            updated = db.handoff_events.update_one(
                {
                    "_id": resolution["case_id"],
                    "history.decision_id": {"$ne": str(result.decision_id)},
                },
                change,
            )
            if not updated.matched_count:
                stored = case(db, resolution["case_id"])
                if not stored or entry not in stored["history"]:
                    raise PyMongoError("Missing resolution target")
    except PyMongoError:
        return result.model_copy(
            update=dict(
                processing_status="publication_pending", next_route="retry", case_id=None
            )
        )
    return result
