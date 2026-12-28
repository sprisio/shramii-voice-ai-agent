"""Committed disposable PostgreSQL and MongoDB, no live generation."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pymongo.errors import AutoReconnect
from sqlalchemy import text

from app.agents.decision import BookingConflict, decide, recover, resolve_case
from app.core.clock import BusinessClock
from app.db.connections import sessions
from app.db.models import Waiting
from app.db.seed import seed
from app.rag.index import Hit, corpus
from app.repositories import documents as docs
from app.repositories import relational as repo
from app.services.batch import allocate, schedule
from app.services.review import case, pending
from scripts.decision import CASES, response, upstream, window


@pytest.fixture
def ctx(fresh_engine, documents, day):
    factory = sessions(fresh_engine)
    with factory.begin() as s:
        assert s.scalar(text("select current_database()")).startswith("shramii_test_")
        assert documents.name.startswith("shramii_test_")
        seed(s, day)
    yield dict(factory=factory, db=documents, clock=BusinessClock())
    assert fresh_engine.pool.checkedout() == 0


def test_mandatory(ctx, local):
    search = Mock()
    doc = next(d for d in corpus() if d.document_id == "repair")
    search.search.return_value = [Hit(document=doc, score=0.65, rank=1)]
    for key, code in zip(
        ["M1", "H", "G", "M4", "D", "E", "F", "I"],
        [
            "invalid_exhausted",
            "no_answer_exhausted",
            "unavailable",
            "unclear",
            "full",
            "safety",
            "pricing",
            "no_contact",
        ],
        strict=True,
    ):
        req = upstream(local, *CASES[key], search=search, **ctx)
        r = decide(req, **ctx)
        assert r.reason_code == code and r.original == r.resulting
        assert decide(req, **ctx).replayed
        assert r.follow_up == (key in ("M1", "H"))
        if key != "I":
            assert case(ctx["db"], r.case_id)["category"] == code
        if key == "F":
            assert r.context["details"]["problem"] == "not cooling"
            assert r.context["question"] == "How much will the repair cost?"
    assert len(pending(ctx["db"])) == 7
    assert len(pending(ctx["db"], "urgent")) == 1
    assert ctx["db"].decision_logs.count_documents({}) == 8
    assert schedule(**ctx)["metrics"]["dispatch_ready"] == 0
    again = upstream(local, "V010", [], [], **ctx)
    assert again.call.call_status == "suppressed"
    assert decide(again, **ctx).contact_suppressed


def test_safety_stop(ctx, local):
    req = upstream(local, "V001", ["1"], ["Do not call me again. I smell smoke."], **ctx)
    r = decide(req, **ctx)
    assert r.contact_suppressed and r.priority == "urgent" and not r.follow_up
    assert case(ctx["db"], r.case_id)["priority"] == "urgent"
    assert schedule(**ctx)["positions"][0]["urgent"]


def test_confirmation(ctx, local):
    for ref, key, code in [("V001", "1", "complete"), ("V002", "3", "same_window")]:
        req = upstream(local, ref, [key], [window(9)], **ctx)
        r = decide(req, **ctx)
        assert r.original == r.resulting and r.reason_code == code
        assert decide(req, **ctx).replayed
        with ctx["factory"]() as s:
            assert repo.visit(s, ref).problem == "leaks"
        with pytest.raises(ValueError, match="Idempotency"):
            decide(req.model_copy(update={"detail": None}), **ctx)
    assert schedule(**ctx)["metrics"]["freed"] == 0


@pytest.mark.parametrize("action", ["accept", "decline", "no_response", "stale"])
def test_offer(ctx, local, action):
    r = decide(upstream(local, *CASES["D"], **ctx), **ctx)
    assert r.alternatives == [16] and r.original.slot == 14 and r.original == r.resulting
    cmd = response(r.case_id, "accept" if action == "stale" else action)
    if action == "stale":
        for key in ["C", "other"]:
            decide(upstream(local, *CASES[key], **ctx), **ctx)
    if action == "accept":
        with pytest.raises(ValueError, match="approval"):
            resolve_case(cmd.model_copy(update={"customer_reply": "not 16-18"}), **ctx)
    result = resolve_case(cmd, **ctx)
    assert result.resulting.slot == (16 if action == "accept" else 14)
    assert resolve_case(cmd, **ctx).replayed
    assert decide(upstream(local, *CASES["A"], **ctx), **ctx).decision_type == "confirm"
    stored = case(ctx["db"], r.case_id)
    assert len(stored["history"]) == 1
    assert (stored["resolution_status"] == "resolved") == (action in {"accept", "decline"})
    if action == "stale":
        assert result.reason_code == "stale_offer"


def test_recovery(ctx, local, monkeypatch):
    for key in ["B", "E"]:
        req = upstream(local, *CASES[key], **ctx)
        with monkeypatch.context() as patch:
            patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("offline")))
            failed = decide(req, **ctx)
            assert failed.processing_status == "publication_pending" and failed.case_id is None
        ok = recover(req.call.workflow_run_id, factory=ctx["factory"], db=ctx["db"])
        assert ok.replayed and ok.processing_status == "complete"
        assert decide(req, **ctx).decision_id == ok.decision_id
    assert schedule(**ctx)["metrics"]["freed"] == 1
    assert len(pending(ctx["db"])) == 1


def test_rollback(ctx, local, monkeypatch):
    request = upstream(local, *CASES["C"], **ctx)
    with monkeypatch.context() as patch:
        original = repo.assign

        def conflict(s, ref, tech, hour, source):
            return original(s, ref, "T001", 16, source)

        patch.setattr(repo, "assign", conflict)
        with pytest.raises(BookingConflict):
            decide(request, **ctx)
    with ctx["factory"]() as s:
        assert not repo.receipt(s, f"decision:{request.call.workflow_run_id}")
        assert len(repo.schedule(s, ctx["clock"].tomorrow())) == 10
    result = decide(request, **ctx)
    assert result.resulting.technician == result.original.technician
    assert decide(request, **ctx).replayed


def test_cancel_rollback(ctx, local, monkeypatch):
    req = upstream(local, *CASES["B"], **ctx)
    original = repo.release

    def fail(s, ref):
        original(s, ref)
        raise RuntimeError("after release")

    with monkeypatch.context() as patch:
        patch.setattr(repo, "release", fail)
        with pytest.raises(RuntimeError):
            decide(req, **ctx)
    assert schedule(**ctx)["metrics"]["occupied"] == 10
    assert decide(req, **ctx).decision_type == "cancel"


def test_fifo(ctx, local):
    for key in ["B", "second"]:
        r = decide(upstream(local, *CASES[key], **ctx), **ctx)
        assert r.resulting is None
    job = uuid4()
    data = allocate(job, **ctx)
    assert [d["customer_id"] for d in data["decisions"]] == ["W001", "W003"]
    assert [d["resulting"]["technician"] for d in data["decisions"]] == ["T001", "T002"]
    assert allocate(job, **ctx)["replayed"]
    assert not allocate(uuid4(), **ctx)["decisions"]
    metrics = schedule(**ctx)["metrics"]
    assert metrics["refilled"] == metrics["freed"] == metrics["allocated"] == 2
    assert metrics["available"] == 2 and metrics["utilization"] == 83.33


def test_ineligible(ctx, local):
    decide(upstream(local, *CASES["B"], **ctx), **ctx)
    with ctx["factory"].begin() as s:
        repo.opt_out(s, "W001")
        s.get_one(Waiting, "W003").status = "withdrawn"
    data = allocate(uuid4(), **ctx)
    assert not data["decisions"] and "No eligible" in data["unfilled"][0][2]
    with ctx["factory"].begin() as s:
        for w in repo.waiting(s, ctx["clock"].tomorrow()):
            w.status = "withdrawn"
    assert not allocate(uuid4(), **ctx)["decisions"]


def test_inactive(ctx, local):
    req = upstream(local, *CASES["A"], **ctx)
    with ctx["factory"].begin() as s:
        repo.technician(s, "T001").active = False
    assert decide(req, **ctx).reason_code == "inactive"


def test_batch_rollback(ctx, local, monkeypatch):
    decide(upstream(local, *CASES["B"], **ctx), **ctx)
    with monkeypatch.context() as patch:
        patch.setattr(repo, "allocate", Mock(side_effect=RuntimeError))
        with pytest.raises(RuntimeError):
            allocate(uuid4(), **ctx)
    assert schedule(**ctx)["metrics"]["occupied"] == 9
    assert len(allocate(uuid4(), **ctx)["decisions"]) == 1


def race(ctx, actions):
    gate = Barrier(2, timeout=8)
    pids = []

    def run(action):
        # Bind each transaction to a distinct checked-out connection.
        with ctx["factory"].kw["bind"].connect() as conn:
            pids.append(conn.scalar(text("select pg_backend_pid()")))
            conn.commit()
            gate.wait()
            try:
                return action({**ctx, "factory": sessions(conn)})
            except ValueError as exc:
                if "Stale" in str(exc):
                    return "stale"
                raise

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(run, a) for a in actions]
        results = [f.result(timeout=25) for f in futures]
    assert len(set(pids)) == 2
    print("PostgreSQL backends", pids)
    return results


@pytest.mark.parametrize("same_visit", [False, True])
def test_race_move(ctx, local, same_visit):
    decide(upstream(local, *CASES["C"], **ctx), **ctx)
    x = upstream(local, *CASES["other"], **ctx)
    y = upstream(
        local,
        "V002" if same_visit else "V007",
        ["2"] if same_visit else ["3"],
        [] if same_visit else [window(16)],
        **ctx,
    )
    results = race(ctx, [lambda c: decide(x, **c), lambda c: decide(y, **c)])
    if same_visit:
        assert results.count("stale") == 1
    else:
        assert sorted(r.decision_type for r in results) == ["alternatives", "move"]
    print([r if isinstance(r, str) else r.decision_type for r in results])


def test_race_batch(ctx, local):
    decide(upstream(local, *CASES["B"], **ctx), **ctx)
    results = race(ctx, [lambda c: allocate(uuid4(), **c)] * 2)
    counts = sorted(len(r["decisions"]) for r in results)
    print("Allocation counts", counts)
    assert counts == [0, 1]
    assert schedule(**ctx)["metrics"]["allocated"] == 1


def test_changed_intent_and_history(ctx, local):
    req = upstream(
        local,
        "V001",
        ["1"],
        ["Actually, I will not be home.", "Actually cancel tomorrow's appointment."],
        **ctx,
    )
    assert decide(req, **ctx).decision_type == "cancel"
    r = decide(upstream(local, *CASES["E"], **ctx), **ctx)
    cmd = response(r.case_id, "reviewed")
    result = resolve_case(cmd, **ctx)
    assert result.original == result.resulting and not result.booking_changed
    assert resolve_case(cmd, **ctx).replayed
    assert len(case(ctx["db"], r.case_id)["history"]) == 1
    assert not pending(ctx["db"])
    assert schedule(**ctx)["metrics"]["dispatch_ready"] == 0


def test_occupied_release(ctx, local):
    decide(upstream(local, *CASES["B"], **ctx), **ctx)
    moved = decide(upstream(local, *CASES["D"], **ctx), **ctx)
    assert moved.resulting.technician == "T002" and moved.resulting.slot == 9
    results = allocate(uuid4(), **ctx)
    assert len(results["decisions"]) == 1
    assert results["decisions"][0]["resulting"]["slot"] == 14
    assert results["schedule"]["metrics"]["refilled"] == 2


def test_conflicting_waiting_visit(ctx, local):
    from app.db.models import Visit

    decide(upstream(local, *CASES["B"], **ctx), **ctx)
    with ctx["factory"].begin() as s:
        s.add(
            Visit(
                id="extra",
                customer_id="W001",
                appliance="AC",
                visit_date=ctx["clock"].tomorrow(),
            )
        )
        s.flush()
        repo.assign(s, "extra", "T002", 16)
    data = allocate(uuid4(), **ctx)
    assert data["decisions"][0]["customer_id"] == "W003"


def test_forged_and_stale(ctx, local):
    req = upstream(local, *CASES["A"], **ctx)
    forged = req.model_copy(deep=True)
    forged.detail.effective_intent = "cancel"
    with pytest.raises(ValueError, match="Unverified"):
        decide(forged, **ctx)
    with ctx["factory"].begin() as s:
        repo.reassign(s, "V001", "T002", 16)
    with pytest.raises(ValueError, match="Stale"):
        decide(req, **ctx)


def test_batch_repair(ctx, local, monkeypatch):
    decide(upstream(local, *CASES["B"], **ctx), **ctx)
    job = uuid4()
    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("offline")))
        data = allocate(job, **ctx)
        assert data["decisions"][0]["processing_status"] == "publication_pending"
    replay = allocate(job, **ctx)
    assert replay["decisions"][0]["processing_status"] == "complete"
    assert replay["schedule"]["metrics"]["allocated"] == 1
    assert ctx["db"].decision_logs.count_documents({}) == 2


def test_technical_case(ctx, local):
    search = Mock()
    search.search.side_effect = OSError("offline")
    req = upstream(local, *CASES["F"], search=search, **ctx)
    r = decide(req, **ctx)
    assert r.reason_code == "technical" and r.original == r.resulting
    assert case(ctx["db"], r.case_id)["category"] == "technical"


def test_race_single_waiter(ctx, local):
    for key in ["B", "second"]:
        decide(upstream(local, *CASES[key], **ctx), **ctx)
    with ctx["factory"].begin() as s:
        s.get_one(Waiting, "W003").status = "withdrawn"
    results = race(ctx, [lambda c: allocate(uuid4(), **c)] * 2)
    winners = [d["customer_id"] for r in results for d in r["decisions"]]
    print("Single eligible waiter", winners)
    assert winners == ["W001"]
    assert schedule(**ctx)["metrics"]["refilled"] == 1


def test_resolution_repair(ctx, local, monkeypatch):
    r = decide(upstream(local, *CASES["D"], **ctx), **ctx)
    cmd = response(r.case_id, "accept")
    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("offline")))
        result = resolve_case(cmd, **ctx)
        assert result.processing_status == "publication_pending"
    assert schedule(**ctx)["metrics"]["dispatch_ready"] == 0
    assert resolve_case(cmd, **ctx).replayed
    assert schedule(**ctx)["metrics"]["dispatch_ready"] == 1
    assert len(case(ctx["db"], r.case_id)["history"]) == 1


def test_confirmation_preference(ctx, local):
    req = upstream(local, "V001", ["1"], [window(16)], **ctx)
    result = decide(req, **ctx)
    assert result.reason_code == "approval" and result.original == result.resulting
    assert result.review_required and not result.booking_changed
