"""All writes participate in the caller's session transaction."""

from collections.abc import Callable
from datetime import date
from uuid import UUID

from sqlalchemy import exists, func, select, true
from sqlalchemy.orm import Session

from app.db.models import (
    Approval,
    Assignment,
    Call,
    Customer,
    Receipt,
    Slot,
    Technician,
    Visit,
    Waiting,
)


def customer(s: Session, ref: str) -> Customer | None:
    return s.get(Customer, ref)


def customers(s: Session):
    return s.scalars(select(Customer).order_by(Customer.id)).all()


def opt_out(s: Session, ref: str):
    s.get_one(Customer, ref).do_not_call = True


def visit(s: Session, ref: str):
    return s.get(Visit, ref)


def visits(s: Session, day: date):
    return s.execute(
        select(Visit, Customer).join(Customer).where(Visit.visit_date == day).order_by(Visit.id)
    ).all()


def set_status(s: Session, ref: str, status: str):
    s.get_one(Visit, ref).status = status


def technician(s: Session, ref: str):
    return s.get(Technician, ref)


def technicians(s: Session):
    return s.scalars(select(Technician).where(Technician.active).order_by(Technician.id)).all()


def schedule(s: Session, day: date, tech: str | None = None):
    stmt = select(Assignment).where(
        Assignment.business_date == day, Assignment.status == "active"
    )
    if tech:
        stmt = stmt.where(Assignment.technician_id == tech)
    return s.scalars(stmt.order_by(Assignment.technician_id, Assignment.slot_id)).all()


def available(s: Session, day: date, tech: str | None = None, slot: int | None = None):
    occupied = exists().where(
        Assignment.technician_id == Technician.id,
        Assignment.slot_id == Slot.id,
        Assignment.status == "active",
        Assignment.business_date == day,
    )
    stmt = (
        select(Technician.id, Slot.id)
        .join_from(Technician, Slot, true())
        .where(Technician.active, ~occupied)
    )
    if tech is not None:
        stmt = stmt.where(Technician.id == tech)
    if slot is not None:
        stmt = stmt.where(Slot.id == slot)
    return s.execute(stmt.order_by(Slot.id, Technician.id)).all()


def assign(s: Session, ref: str, tech: str, slot: int, source: str = "booking") -> Assignment:
    appointment = s.get_one(Visit, ref, with_for_update=True)
    if (
        appointment.status in {"cancelled", "completed"}
        or not s.get_one(Technician, tech).active
    ):
        raise ValueError("Inactive technician or visit")
    row = Assignment(
        visit_id=ref,
        technician_id=tech,
        slot_id=slot,
        business_date=appointment.visit_date,
        source=source,
    )
    s.add(row)
    s.flush()
    return row


def release(s: Session, ref: str):
    s.get_one(Visit, ref, with_for_update=True)
    row = s.execute(
        select(Assignment)
        .where(Assignment.visit_id == ref, Assignment.status == "active")
        .with_for_update()
    ).scalar_one()
    row.status = "released"
    s.flush()


def reassign(s: Session, ref: str, tech: str, slot: int):
    release(s, ref)
    return assign(s, ref, tech, slot, "move")


def waiting(s: Session, day: date, slot: int | None = None):
    stmt = select(Waiting).where(Waiting.eligible_date == day, Waiting.status == "waiting")
    if slot is not None:
        stmt = (
            stmt.join(Approval)
            .join(Customer, Customer.id == Waiting.customer_id)
            .where(Approval.slot_id == slot, ~Customer.do_not_call)
        )
    return s.scalars(stmt.order_by(Waiting.position, Waiting.customer_id)).all()


def allocate(s: Session, customer_id: str, ref: str):
    row = s.get_one(Waiting, customer_id, with_for_update=True, populate_existing=True)
    appointment = s.get_one(Visit, ref)
    approved = s.scalar(
        select(Assignment.id)
        .join(Approval, Approval.slot_id == Assignment.slot_id)
        .where(
            Assignment.visit_id == ref,
            Assignment.status == "active",
            Approval.customer_id == customer_id,
        )
    )
    if (
        row.status != "waiting"
        or approved is None
        or appointment.customer_id != customer_id
        or (appointment.visit_date != row.eligible_date)
    ):
        raise ValueError("Waiting entry and visit must match")
    row.status = "allocated"
    row.allocated_visit = ref


def append_attempt(
    s: Session, ref: str, run: UUID, number: int, key: str | None, response: str, outcome: str
):
    row = Call(
        visit_id=ref,
        workflow_run_id=run,
        attempt_number=number,
        raw_key=key,
        response=response,
        outcome=outcome,
    )
    s.add(row)
    s.flush()
    return row


def attempts(s: Session, *, ref: str | None = None, run: UUID | None = None):
    stmt = select(Call)
    if ref is not None:
        stmt = stmt.where(Call.visit_id == ref)
    if run is not None:
        stmt = stmt.where(Call.workflow_run_id == run)
    return s.scalars(
        stmt.order_by(Call.created_at, Call.workflow_run_id, Call.attempt_number)
    ).all()


def receipt(s: Session, key: str):
    return s.get(Receipt, key)


def once(
    s: Session,
    key: str,
    category: str,
    payload: dict,
    action: Callable[[], dict],
    ref: str | None = None,
) -> dict:
    """Serialize claims until commit. Only transactional SQL belongs in action."""
    s.scalar(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    previous = receipt(s, key)
    if previous:
        if (previous.category, previous.payload, previous.visit_id) != (category, payload, ref):
            raise ValueError("Idempotency key reused for different input")
        return previous.result
    result = action()
    s.add(Receipt(id=key, category=category, payload=payload, result=result, visit_id=ref))
    s.flush()
    return result
