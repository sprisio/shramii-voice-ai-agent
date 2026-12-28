from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from pymongo.errors import AutoReconnect
from sqlalchemy import text

from app.agents.calling import CallFailure, run_call
from app.db.connections import sessions
from app.db.seed import seed
from app.repositories import documents as docs
from app.repositories import relational as repo
from app.schemas.calling import CallRequest
from app.services.simulation import Scripted, SimulationError


@pytest.fixture
def deps(engine, documents, day, local):
    factory = sessions(engine)
    with factory.begin() as s:
        seed(s, day)
        before = snapshot(s, day)
    yield dict(factory=factory, settings=local, db=documents)
    with factory() as s:
        assert snapshot(s, day) == before
    assert engine.pool.checkedout() == 0


def snapshot(s, day):
    return (
        [(a.id, a.visit_id, a.technician_id, a.slot_id) for a in repo.schedule(s, day)],
        [(v.id, v.status, v.version) for v, _ in repo.visits(s, day)],
        [w.customer_id for w in repo.waiting(s, day)],
    )


@pytest.mark.parametrize(
    "inputs,expected,route",
    [
        (["1"], ["confirm"], "detail_agent"),
        (["2"], ["cancel"], "decision_agent"),
        (["3"], ["reschedule"], "detail_agent"),
        (["7", " 1 "], ["invalid", "confirm"], "detail_agent"),
        (["7", "9", "1"], ["invalid", "invalid"], "decision_agent"),
        ([None, "1"], ["no_answer", "confirm"], "detail_agent"),
        ([None, None], ["no_answer", "no_answer"], "decision_agent"),
        (["7", None], ["invalid", "no_answer"], "decision_agent"),
        ([None, "01"], ["no_answer", "invalid"], "decision_agent"),
    ],
)
def test_real_history(deps, inputs, expected, route):
    req = CallRequest(visit_id="V003")
    run = req.workflow_run_id
    adapter = Scripted(inputs)
    result = run_call(req, adapter, **deps)
    assert result.attempts_used == len(expected) and result.next_route == route
    assert result.requires_follow_up == (expected[-1] in {"invalid", "no_answer"})
    if inputs[0] == "7":
        assert any("1, 2 or 3" in line for line in adapter.history)
    replay = Scripted(inputs)
    assert run_call(req, replay, **deps) == result and replay.history == []
    with deps["factory"]() as s:
        rows = repo.attempts(s, run=run)
        assert [r.response for r in rows] == expected
        assert [r.raw_key for r in rows] == inputs[: len(expected)]
        transcripts = docs.records(deps["db"], docs.Transcript, run=run)
        assert len(transcripts) == len(rows)
        for n, (r, t) in enumerate(zip(rows, transcripts, strict=True), 1):
            assert t["_id"] == str(r.id)
            assert t["visit_id"] == r.visit_id == req.visit_id
            assert t["customer_id"] == result.customer_id
            assert t["attempt_number"] == r.attempt_number == n
            if r.raw_key is None:
                assert t["messages"] == ["Event: No answer"]
            else:
                assert t["messages"][1] == "Customer: " + r.raw_key


@pytest.mark.parametrize(
    "ref,inputs",
    [("V002", ["मुझे दोबारा कॉल मत करना।", "1"]), ("V010", ["7", "Do not call me again"])],
)
def test_optout_and_suppression(deps, ref, inputs):
    req = CallRequest(visit_id=ref)
    result = run_call(req, Scripted(inputs), **deps)
    assert result.call_status == "opted_out" and result.next_route == "end"
    assert result.attempts_used == (1 if ref == "V002" else 2)
    docs_for_run = docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)
    assert any(
        "Customer: " + inputs[result.attempts_used - 1] in d["messages"] for d in docs_for_run
    )
    suppressed = CallRequest(visit_id=ref)
    adapter = Mock()
    assert run_call(req, adapter, **deps) == result
    blocked = run_call(suppressed, adapter, **deps)
    assert blocked.call_status == "suppressed" and blocked.attempts_used == 0
    assert not adapter.mock_calls
    with deps["factory"]() as s:
        assert repo.customer(s, result.customer_id).do_not_call
        assert not repo.attempts(s, run=suppressed.workflow_run_id)
        receipt = repo.receipt(s, f"ivr:{suppressed.workflow_run_id}:1")
        assert receipt.result["result"]["call_status"] == "suppressed"
    assert not docs.records(deps["db"], docs.Transcript, run=suppressed.workflow_run_id)


def test_retry_rechecks_suppression(deps):
    class StopBetweenTurns(Scripted):
        def tell(self, message):
            with deps["factory"].begin() as s:
                repo.opt_out(s, "C005")

    adapter = StopBetweenTurns(["7", "1"])
    result = run_call(CallRequest(visit_id="V005"), adapter, **deps)
    assert result.call_status == "suppressed" and result.attempts_used == 1
    assert len(adapter.history) == 2


def test_incomplete_then_resume(deps):
    request = CallRequest(visit_id="V004")
    with pytest.raises(SimulationError):
        run_call(request, Scripted(["7"]), **deps)
    with deps["factory"]() as s:
        assert [a.raw_key for a in repo.attempts(s, run=request.workflow_run_id)] == ["7"]
    adapter = Scripted(["7", "1"])
    assert run_call(request, adapter, **deps).normalized_intent == "confirm"
    assert "Customer: 7" not in adapter.history
    with pytest.raises(ValueError, match="conflicts"):
        run_call(request, Scripted(["2"]), **deps)
    with pytest.raises(ValueError, match="Idempotency"):
        run_call(
            CallRequest(visit_id="V001", workflow_run_id=request.workflow_run_id),
            Scripted(["7"]),
            **deps,
        )


def test_disable_retry(deps):
    deps["settings"] = deps["settings"].model_copy(update={"call_max_retries": 0})
    result = run_call(CallRequest(visit_id="V001"), Scripted(["7", "1"]), **deps)
    assert result.call_status == "invalid_exhausted" and result.attempts_used == 1


def test_no_contact_on_bad_input(deps):
    adapter = Mock()
    for req in [
        CallRequest(visit_id="missing"),
        CallRequest(visit_id="V001", customer_id="C009"),
    ]:
        with pytest.raises(ValueError):
            run_call(req, adapter, **deps)
    assert not adapter.mock_calls


def test_adapter_failure(deps):
    adapter = Mock()
    adapter.ask.side_effect = OSError("offline")
    req = CallRequest(visit_id="V001")
    with pytest.raises(CallFailure, match="Simulation"):
        run_call(req, adapter, **deps)
    with deps["factory"]() as s:
        assert not repo.attempts(s, run=req.workflow_run_id)


def test_mongo_failure_after_commit(deps, monkeypatch):
    req = CallRequest(visit_id="V008")
    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("controlled")))
        with pytest.raises(CallFailure, match="repair"):
            run_call(req, Scripted(["Stop calling me"]), **deps)
    with deps["factory"]() as s:
        assert repo.customer(s, "C008").do_not_call
        assert len(repo.attempts(s, run=req.workflow_run_id)) == 1
    assert not docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)
    adapter = Mock()
    for _ in range(2):
        assert run_call(req, adapter, **deps).call_status == "opted_out"
    assert not adapter.mock_calls
    assert len(docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)) == 1


def test_sql_failure_rolls_back(deps, monkeypatch):
    req = CallRequest(visit_id="V009")
    original = repo.append_attempt

    def violate(s, *args):
        original(s, *args)
        s.execute(text("SELECT 1/0"))

    monkeypatch.setattr(repo, "append_attempt", violate)
    adapter = Scripted(["Stop calling me"])
    with pytest.raises(CallFailure, match="SQL"):
        run_call(req, adapter, **deps)
    with deps["factory"]() as s:
        assert not repo.customer(s, "C009").do_not_call
        assert not repo.attempts(s, run=req.workflow_run_id)
        assert not repo.receipt(s, f"ivr:{req.workflow_run_id}:1")
    assert not docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)
    assert len(adapter.history) == 2


def test_concurrent_replay(deps):
    gate = Barrier(2, timeout=5)
    req = CallRequest(visit_id="V006")

    def simulate(adapter):
        gate.wait()
        return run_call(req, adapter, **deps)

    adapters = [Scripted(["1"]), Scripted(["1"])]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(simulate, adapters, timeout=15))
    assert results[0] == results[1]
    assert sum(bool(a.history) for a in adapters) == 1
    with deps["factory"]() as s:
        assert len(repo.attempts(s, run=req.workflow_run_id)) == 1
    assert len(docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)) == 1


def test_conflicting_transcript_is_not_overwritten(deps):
    req = CallRequest(visit_id="V001")
    run_call(req, Scripted(["1"]), **deps)
    deps["db"].call_transcripts.update_one(
        {"workflow_run_id": str(req.workflow_run_id)}, {"$set": {"messages": ["conflict"]}}
    )
    adapter = Mock()
    with pytest.raises(CallFailure, match="conflicts"):
        run_call(req, adapter, **deps)
    assert not adapter.mock_calls
    assert docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)[0][
        "messages"
    ] == ["conflict"]


def test_recover_incomplete_run(deps, monkeypatch):
    req = CallRequest(visit_id="V004")
    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("controlled")))
        with pytest.raises(CallFailure, match="repair"):
            run_call(req, Scripted([None, "1"]), **deps)
    adapter = Scripted([None, "1"])
    result = run_call(req, adapter, **deps)
    assert result.normalized_intent == "confirm"
    assert "Event: No answer" not in adapter.history
    assert [
        d["attempt_number"]
        for d in docs.records(deps["db"], docs.Transcript, run=req.workflow_run_id)
    ] == [1, 2]
