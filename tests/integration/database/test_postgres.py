from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import BusinessClock
from app.db.models import Assignment, Base, Slot, Visit
from app.db.seed import seed
from app.repositories import relational as repo


def test_migration(engine):
    with engine.connect() as conn:
        assert conn.scalar(text("select version_num from alembic_version")) == "0002"
        metadata = inspect(conn)
        assert set(metadata.get_table_names()) == set(Base.metadata.tables) | {
            "alembic_version"
        }
        indexes = {
            i["name"]
            for i in metadata.get_indexes("assignments")
            if i["unique"] and i["dialect_options"].get("postgresql_where")
        }
        assert {"uq_active_position", "uq_active_visit"} <= indexes
        assert len(metadata.get_foreign_keys("assignments")) == 3


def test_seed_and_replay(session, day):
    s = session
    repo.opt_out(s, "C010")
    repo.set_status(s, "V001", "confirmed")
    assert seed(s, day) == {"seeded_for": day.isoformat()}
    s.commit()
    assert repo.customer(s, "C010").do_not_call
    assert repo.visit(s, "V001").status == "confirmed"
    assert len(repo.customers(s)) == 14
    assert len(repo.technicians(s)) == 3
    assert repo.technician(s, "T001").active
    assert len(s.scalars(select(Slot)).all()) == 4
    assert len(repo.visits(s, day)) == 10
    assert len(repo.waiting(s, day)) == 4
    rows = repo.schedule(s, day)
    assert len(rows) == len({(a.technician_id, a.slot_id) for a in rows}) == 10
    assert len(repo.schedule(s, day, "T001")) == 4
    assert repo.available(s, day) == [("T002", 16), ("T003", 16)]
    assert not repo.available(s, day, slot=9)
    assert next(a for a in rows if a.visit_id == "V007").slot_id == 14
    with pytest.raises(ValueError, match="Idempotency"):
        seed(s, day + timedelta(days=1))


def test_fixed_seed(engine):
    day = BusinessClock(now=lambda: datetime(2031, 12, 31, 18, 30, tzinfo=UTC)).tomorrow()
    with Session(engine) as s:
        seed(s, day)
        assert day.isoformat() == "2032-01-02"
        assert len(repo.schedule(s, day)) == 10


def test_query(session, day):
    query = Path(__file__).resolve().parents[3] / "scripts/tomorrow.sql"
    rows = session.execute(text(query.read_text())).all()
    assert [(r.technician, r.customer) for r in rows] == [
        (f"T{t:03}", f"C{n:03}") for t in (1, 2, 3) for n in range(t, 11, 3)
    ]
    assert all(r.visit_date == day and r.booking_status == "booked" for r in rows)


@pytest.mark.parametrize(
    "case,code",
    [
        ("wrong_date", "23503"),
        ("foreign", "23503"),
        ("slot", "23505"),
        ("visit", "23505"),
        ("bad_window", "23514"),
        ("duplicate_window", "23514"),
    ],
)
def test_enforcement(session, day, case, code):
    s = session
    with pytest.raises(IntegrityError) as exc, s.begin():
        if case in {"bad_window", "duplicate_window"}:
            s.add(
                Slot(
                    id=10,
                    starts=time(9),
                    ends=time(8 if case == "bad_window" else 11),
                    label="different",
                )
            )
        elif case == "visit":
            repo.assign(s, "V001", "T002", 16)
        elif case == "slot":
            repo.reassign(s, "V007", "T001", 9)
        else:
            s.add(
                Assignment(
                    visit_id="V001",
                    technician_id="missing" if case == "foreign" else "T002",
                    business_date=day + timedelta(days=case == "wrong_date"),
                    slot_id=16,
                    source="booking",
                    status="released",
                )
            )
    assert exc.value.orig.sqlstate == code
    assert len(repo.schedule(s, day)) == 10
    assert [(a.visit_id, a.slot_id) for a in repo.schedule(s, day, "T001")][2] == ("V007", 14)


def test_rollback(session, day):
    with pytest.raises(RuntimeError), session.begin():
        repo.reassign(session, "V007", "T002", 16)
        repo.opt_out(session, "C007")
        session.flush()
        raise RuntimeError("abort")
    assert not repo.customer(session, "C007").do_not_call
    assert repo.available(session, day, "T002", 16)
    assert not repo.available(session, day, "T001", 14)


def test_release_and_allocate(session, day):
    s = session
    assert [w.customer_id for w in repo.waiting(s, day, 9)] == ["W001", "W003"]
    repo.release(s, "V001")
    s.add(Visit(id="new", customer_id="W001", appliance="AC", visit_date=day))
    s.flush()
    repo.assign(s, "new", "T001", 9, "waiting")
    repo.allocate(s, "W001", "new")
    s.commit()
    assert len(repo.schedule(s, day)) == 10
    assert [w.customer_id for w in repo.waiting(s, day, 9)] == ["W003"]
    assert repo.visit(s, "new").customer_id == "W001"


def test_once(session):
    s = session
    calls = []

    def change():
        calls.append(1)
        return {"value": len(calls)}

    for _ in range(2):
        assert repo.once(s, "key", "change", {"n": 1}, change, "V001") == {"value": 1}
        s.commit()
    with pytest.raises(ValueError):
        repo.once(s, "key", "change", {"n": 2}, change, "V001")
    assert calls == [1]


def test_call_history(session):
    run = uuid4()
    for n, (key, value) in enumerate([("7", "invalid"), ("1", "confirm")], 1):
        repo.append_attempt(session, "V003", run, n, key, value, "recorded")
    session.commit()
    assert [a.raw_key for a in repo.attempts(session, ref="V003")] == ["7", "1"]
    assert [a.response for a in repo.attempts(session, run=run)] == ["invalid", "confirm"]


def test_waiting_fill_rollback(session, day):
    with pytest.raises(ValueError, match="Waiting entry"), session.begin():
        session.add(Visit(id="new", customer_id="W001", appliance="AC", visit_date=day))
        session.flush()
        repo.assign(session, "new", "T002", 16, "waiting")
        repo.allocate(session, "W001", "new")
    assert repo.visit(session, "new") is None
    assert len(repo.waiting(session, day)) == 4
    assert repo.available(session, day, "T002", 16)


def test_cancelled_history_does_not_occupy(session, day):
    first = repo.schedule(session, day, "T001")[0]
    first.status = "cancelled"
    session.flush()
    repo.reassign(session, "V007", "T001", 9)
    session.commit()
    assert repo.schedule(session, day, "T001")[0].visit_id == "V007"
    assert session.get(Assignment, first.id).status == "cancelled"


def test_no_answer_and_optout(session):
    run = uuid4()
    repo.append_attempt(session, "V004", run, 1, None, "no_answer", "silent")
    repo.append_attempt(session, "V004", run, 2, None, "opt_out", "stop")
    repo.opt_out(session, "C004")
    session.commit()
    assert repo.customer(session, "C004").do_not_call
    assert repo.visit(session, "V004").status == "booked"
    assert [a.response for a in repo.attempts(session, run=run)] == ["no_answer", "opt_out"]
