"""PostgreSQL owns reservations, release history and the day writer lock."""

from datetime import UTC, date
from uuid import UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Assignment, Customer, Technician, Visit
from app.repositories import relational as repo
from app.schemas.decision import Outcome, Position
from app.services.decision_rules import REASONS


class BookingConflict(RuntimeError):
    """Retry the same command after rollback."""


def lock_day(s: Session, day: date):
    s.scalar(select(func.pg_advisory_xact_lock(7007, day.toordinal())))
    return set(
        s.scalars(
            select(Technician.id)
            .where(Technician.active)
            .order_by(Technician.id)
            .with_for_update()
        )
    )


def position(row: Assignment) -> Position:
    return Position(
        technician=row.technician_id, slot=row.slot_id, assignment_id=row.id, source=row.source
    )


def locked(s: Session, ref: str, day: date, customer_id: str):
    v = s.get_one(Visit, ref, with_for_update=True)
    if v.customer_id != customer_id or v.visit_date != day:
        raise ValueError("Visit owner or date mismatch")
    c = s.get_one(Customer, customer_id, with_for_update=True)
    a = s.scalar(
        select(Assignment)
        .where(Assignment.visit_id == ref, Assignment.status == "active")
        .with_for_update()
    )
    return v, c, a


def move(s: Session, v: Visit, a: Assignment, target: int):
    free = repo.available(s, v.visit_date)
    options = sorted({hour for tech, hour in free if hour != a.slot_id})
    candidates = [tech for tech, hour in free if hour == target]
    if not candidates:
        return a, options
    tech = min(candidates, key=lambda t: (t != a.technician_id, t))
    return repo.reassign(s, v.id, tech, target), []


def outcome(
    s,
    clock,
    run: UUID,
    v: Visit,
    action,
    code,
    before,
    after,
    *,
    review=False,
    suppressed=False,
    options=None,
    context=None,
    new_case=True,
):
    s.flush()
    now = clock.now().astimezone(UTC)
    return Outcome(
        decision_id=uuid5(run, "decision"),
        workflow_run_id=run,
        customer_id=v.customer_id,
        visit_id=v.id,
        day=v.visit_date,
        version=v.version,
        created_at=now.replace(microsecond=now.microsecond // 1000 * 1000),
        original=before,
        resulting=position(after) if after else None,
        decision_type=action,
        reason_code=code,
        reason=f"{v.id} · {REASONS[code]}",
        priority=v.priority,
        review_required=review,
        contact_suppressed=suppressed,
        follow_up=action == "follow_up" and not suppressed,
        alternatives=options or [],
        booking_changed=action in {"confirm", "move", "cancel", "allocate"},
        case_id=uuid5(run, "case") if review and new_case else None,
        next_route="human_handoff" if review else "end",
        context=context or {},
    ).model_dump(mode="json")
