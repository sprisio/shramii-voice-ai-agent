"""Stable public references are also primary keys for demo entities."""

from datetime import date, datetime, time
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Created:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Audited(Created):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Customer(Audited, Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    contact: Mapped[str] = mapped_column(unique=True)
    address: Mapped[str]
    language: Mapped[str]
    do_not_call: Mapped[bool] = mapped_column(server_default=text("false"))
    __table_args__ = (CheckConstraint("language in ('hi','en','mixed')"),)


class Technician(Audited, Base):
    __tablename__ = "technicians"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class Slot(Base):
    __tablename__ = "schedule_slots"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    starts: Mapped[time]
    ends: Mapped[time]
    label: Mapped[str] = mapped_column(unique=True)
    __table_args__ = (
        CheckConstraint(
            "id in (9,11,14,16) and starts=make_time(id,0,0) and ends=make_time(id+2,0,0)",
            name="fixed_window",
        ),
        CheckConstraint(
            "label=to_char(starts,'HH24:MI') || '-' || to_char(ends,'HH24:MI')",
            name="slot_label",
        ),
    )


class Visit(Audited, Base):
    __tablename__ = "visits"
    id: Mapped[str] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    appliance: Mapped[str]
    problem: Mapped[str | None]
    landmark: Mapped[str | None]
    visit_date: Mapped[date] = mapped_column(index=True)
    preferred_slot: Mapped[int | None] = mapped_column(ForeignKey("schedule_slots.id"))
    status: Mapped[str] = mapped_column(server_default="booked")
    priority: Mapped[str] = mapped_column(server_default="normal")
    version: Mapped[int] = mapped_column(server_default="1")
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        UniqueConstraint("id", "visit_date"),
        CheckConstraint("status in ('booked','confirmed','review','cancelled','completed')"),
        CheckConstraint("priority in ('normal','urgent')"),
    )


class Assignment(Audited, Base):
    __tablename__ = "assignments"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    visit_id: Mapped[str]
    technician_id: Mapped[str] = mapped_column(ForeignKey("technicians.id"))
    slot_id: Mapped[int] = mapped_column(ForeignKey("schedule_slots.id"))
    business_date: Mapped[date]
    status: Mapped[str] = mapped_column(server_default="active")
    source: Mapped[str]
    __table_args__ = (
        ForeignKeyConstraint(["visit_id", "business_date"], ["visits.id", "visits.visit_date"]),
        CheckConstraint("status in ('active','released','cancelled')"),
        CheckConstraint("source in ('seed','booking','move','waiting','human')"),
        Index(
            "uq_active_position",
            "technician_id",
            "business_date",
            "slot_id",
            unique=True,
            postgresql_where=text("status='active'"),
        ),
        Index(
            "uq_active_visit", "visit_id", unique=True, postgresql_where=text("status='active'")
        ),
        Index("ix_day_status", "business_date", "status"),
    )


class Waiting(Audited, Base):
    __tablename__ = "waiting_list"
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), primary_key=True)
    appliance: Mapped[str]
    problem: Mapped[str]
    eligible_date: Mapped[date]
    position: Mapped[int]
    status: Mapped[str] = mapped_column(server_default="waiting")
    allocated_visit: Mapped[str | None] = mapped_column(ForeignKey("visits.id"), unique=True)
    __table_args__ = (
        UniqueConstraint("eligible_date", "position"),
        CheckConstraint("position > 0 and status in ('waiting','allocated','withdrawn')"),
        CheckConstraint("(status='allocated') = (allocated_visit is not null)"),
    )


class Approval(Base):
    __tablename__ = "waiting_windows"
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("waiting_list.customer_id"), primary_key=True
    )
    slot_id: Mapped[int] = mapped_column(ForeignKey("schedule_slots.id"), primary_key=True)


class Call(Created, Base):
    __tablename__ = "call_responses"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id"), index=True)
    workflow_run_id: Mapped[UUID]
    attempt_number: Mapped[int]
    raw_key: Mapped[str | None]
    response: Mapped[str]
    outcome: Mapped[str]
    __table_args__ = (
        UniqueConstraint("workflow_run_id", "visit_id", "attempt_number"),
        CheckConstraint("attempt_number>0"),
        CheckConstraint(
            "response in ('confirm','cancel','reschedule','invalid','no_answer','opt_out')"
        ),
    )


class Receipt(Created, Base):
    __tablename__ = "operation_receipts"
    id: Mapped[str] = mapped_column(primary_key=True)
    category: Mapped[str]
    visit_id: Mapped[str | None] = mapped_column(ForeignKey("visits.id"))
    payload: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[dict] = mapped_column(JSONB)
