"""Greedy allocation over durable releases only."""

from uuid import UUID, uuid5

from pymongo.errors import PyMongoError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import Approval, Assignment, Customer, Slot, Visit, Waiting
from app.repositories import relational as repo
from app.schemas.decision import Outcome
from app.services.review import publish
from app.services.scheduling import BookingConflict, lock_day, outcome


def releases(s, day):
    return {
        (r.technician_id, r.slot_id)
        for r in s.scalars(
            select(Assignment).where(
                Assignment.business_date == day, Assignment.status == "released"
            )
        )
    }


def eligible(s, day, slot):
    busy = select(Visit.customer_id).where(
        Visit.visit_date == day, Visit.status.not_in(["cancelled", "completed"])
    )
    return s.scalar(
        select(Waiting)
        .join(Approval)
        .join(Customer, Customer.id == Waiting.customer_id)
        .where(
            Waiting.eligible_date == day,
            Waiting.status == "waiting",
            Waiting.allocated_visit.is_(None),
            Approval.slot_id == slot,
            ~Customer.do_not_call,
            Waiting.customer_id.not_in(busy),
        )
        .order_by(Waiting.position, Waiting.customer_id)
        .limit(1)
        .with_for_update()
    )


def _fill(s, day, clock, job):
    freed = releases(s, day)
    decisions = []
    empty = []
    for tech, slot in repo.available(s, day):
        if (tech, slot) not in freed:
            empty.append([tech, slot, "Originally unused capacity"])
            continue
        row = eligible(s, day, slot)
        if not row:
            empty.append([tech, slot, "No eligible waiting customer approved this window"])
            continue
        run = uuid5(job, f"{tech}:{slot}")
        ref = f"WV-{run.hex}"
        v = Visit(
            id=ref,
            customer_id=row.customer_id,
            visit_date=day,
            appliance=row.appliance,
            problem=row.problem,
            preferred_slot=slot,
            status="confirmed",
        )
        s.add(v)
        s.flush()
        a = repo.assign(s, ref, tech, slot, "waiting")
        repo.allocate(s, row.customer_id, ref)
        record = outcome(
            s,
            clock,
            run,
            v,
            "allocate",
            "fifo",
            None,
            a,
            context={"batch": str(job), "position": row.position},
        )
        decisions.append(
            repo.once(
                s,
                f"decision:{run}",
                "decision",
                {"batch": str(job), "tech": tech, "slot": slot},
                lambda record=record: record,
                ref,
            )
        )
    return {"decisions": decisions, "unfilled": empty}


def allocate(job: UUID, *, factory, db, clock):
    day = clock.tomorrow()
    key = f"batch:{job}"
    with factory.begin() as s:
        lock_day(s, day)
        replayed = bool(repo.receipt(s, key))
        try:
            saved = repo.once(
                s, key, "batch", {"day": day.isoformat()}, lambda: _fill(s, day, clock, job)
            )
        except IntegrityError as exc:
            raise BookingConflict("Batch conflict. All allocations rolled back.") from exc
    results = [
        publish(db, Outcome.model_validate(row).model_copy(update={"replayed": replayed}))
        for row in saved["decisions"]
    ]
    try:
        current = _schedule(factory, db, day)
    except PyMongoError:
        current = None
    return dict(
        job=str(job),
        processing_status="complete"
        if current and all(r.processing_status == "complete" for r in results)
        else "publication_pending",
        replayed=replayed,
        unfilled=saved["unfilled"],
        decisions=[r.model_dump(mode="json") for r in results],
        schedule=current,
    )


def schedule(*, factory, db, clock):
    return _schedule(factory, db, clock.tomorrow())


def _schedule(factory, db, day):
    with factory.begin() as s:
        lock_day(s, day)
        techs = repo.technicians(s)
        slots = s.scalars(select(Slot).order_by(Slot.id)).all()
        visits = {v.id: v for v, c in repo.visits(s, day)}
        active = {(a.technician_id, a.slot_id): a for a in repo.schedule(s, day)}
        freed = releases(s, day)
        remaining = len(repo.waiting(s, day))
        served = s.scalar(
            select(func.count(Waiting.customer_id)).where(
                Waiting.eligible_date == day, Waiting.status == "allocated"
            )
        )
        moved = set(
            s.scalars(
                select(Assignment.visit_id).where(
                    Assignment.business_date == day, Assignment.source == "move"
                )
            )
        )
    cases = list(
        db.handoff_events.find({"resolution_status": "pending", "context.day": day.isoformat()})
    )
    pending = {r["visit_id"] for r in cases}
    rows = []
    for tech in techs:
        for slot in slots:
            key = (tech.id, slot.id)
            a = active.get(key)
            v = visits[a.visit_id] if a else None
            confirmed = bool(v and v.status == "confirmed")
            review = bool(v and (v.status == "review" or v.id in pending))
            rows.append(
                dict(
                    technician=tech.id,
                    name=tech.name,
                    window=slot.label,
                    customer=v.customer_id if v else None,
                    visit=v.id if v else None,
                    appliance=v.appliance if v else None,
                    status=v.status if v else "available",
                    source=a.source if a else None,
                    confirmed=confirmed,
                    review=review,
                    urgent=bool(v and v.priority == "urgent"),
                    released=key in freed,
                    dispatch_ready=confirmed and not review and v.priority == "normal",
                )
            )
    total = len(rows)
    occupied = sum(bool(r["visit"]) for r in rows)
    confirmed = sum(r["confirmed"] for r in rows)
    return dict(
        day=day.isoformat(),
        positions=rows,
        metrics=dict(
            capacity=total,
            occupied=occupied,
            available=total - occupied,
            confirmed=confirmed,
            dispatch_ready=sum(r["dispatch_ready"] for r in rows),
            preserved_unconfirmed=occupied - confirmed,
            cancelled=sum(v.status == "cancelled" for v in visits.values()),
            rescheduled=len(moved),
            pending_cases=len(cases),
            urgent_cases=sum(r["priority"] == "urgent" for r in cases),
            allocated=served,
            waiting=remaining,
            utilization=round(100 * occupied / total, 2) if total else 0,
            freed=len(freed),
            refilled=len(freed & active.keys()),
        ),
    )
