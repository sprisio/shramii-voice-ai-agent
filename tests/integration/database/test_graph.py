"""Compiled graph, PostgreSQL checkpoints and real stores. No external APIs."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pymongo.errors import AutoReconnect

from app.core.clock import BusinessClock
from app.db.connections import sessions
from app.db.seed import seed
from app.graph.batch import get_batch_summary, reconcile_schedule, run_batch
from app.graph.checkpoint import checkpoints
from app.graph.service import Start, Workflow, WorkflowError
from app.rag.index import Hit, corpus
from app.repositories import documents as docs
from app.services.extraction import ExtractionError
from app.services.fixture_extraction import AWAY, EN, HI, VAGUE
from scripts.decision import Example, window
from scripts.workflow import effects, scripts


@pytest.fixture
def deps(fresh_engine, documents, local, day):
    factory = sessions(fresh_engine)
    with factory.begin() as s:
        seed(s, day)
    search = Mock()
    search.search.return_value = [
        Hit(document=d, rank=1, score=0.9) for d in corpus() if d.document_id == "ac"
    ]
    return dict(
        factory=factory,
        db=documents,
        clock=BusinessClock(),
        provider=Example(),
        search=search,
        settings=local,
    )


@pytest.fixture
def w(deps, fresh_engine):
    with checkpoints(fresh_engine) as saver:
        yield Workflow(saver, **deps)


@pytest.mark.parametrize(
    "visit,key,replies,code",
    [
        ("V002", "1", [HI], "complete"),
        ("V007", "1", [EN], "complete"),
        ("V007", "3", [window(16)], "approved_move"),
        ("V001", "2", [], "explicit_cancellation"),
        (
            "V001",
            "1",
            [AWAY, "Actually cancel tomorrow's appointment."],
            "explicit_cancellation",
        ),
        ("V001", "1", [VAGUE, window(9)], "complete"),
        ("V001", "1", [VAGUE, VAGUE], "unclear"),
        ("V001", "1", ["Do not call me again."], "no_contact"),
        ("V001", "1", ["Smoke! How much will the repair cost?"], "safety"),
    ],
)
def test_paths(w, visit, key, replies, code):
    req = Start(visit_id=visit, keys=[key], replies=replies)
    r = w.start_workflow(req)
    assert r.decision["reason_code"] == code
    assert r.history.count("detail_agent") == len(replies)
    assert w.start_workflow(req) == r
    assert r.status == ("pending" if code in {"unclear", "safety"} else "completed")
    if code == "no_contact":
        assert w.start_workflow(Start(visit_id=visit)).decision["contact_suppressed"]


def test_interactive(w):
    r = w.start_workflow(Start(visit_id="V001"))
    assert r.pending["kind"] == "ivr" and not effects(w, r)["attempts"]
    r = w.resume_customer_input(r.run, r.pending["token"], "7")
    assert effects(w, r)["attempts"] == ["invalid"]
    token = r.pending["token"]
    r = w.resume_customer_input(r.run, token, "1")
    assert r.pending["kind"] == "customer"
    with pytest.raises(WorkflowError):
        w.resume_customer_input(r.run, token, "2")
    r = w.resume_customer_input(r.run, r.pending["token"], window(9))
    assert w.get_workflow_result(r.run).status == "completed"
    assert effects(w, r)["attempts"] == ["invalid", "confirm"]


def test_restart(fresh_engine, deps):
    with checkpoints(fresh_engine) as saver:
        w = Workflow(saver, **deps)
        r = w.start_workflow(Start(visit_id="V001", keys=["7", "7"]))
        assert r.pending["kind"] == "human"
    with checkpoints(fresh_engine) as saver:
        w = Workflow(saver, **deps)
        assert w.get_workflow_status(r.run) == r

        def finish(case):
            return w.resume_human_review(
                r.run, r.pending["token"], case, "operator", "Reviewed"
            )

        with pytest.raises(WorkflowError):
            finish(uuid4())
        final = finish(r.pending["case_id"])
        assert final.status == "completed"
        with pytest.raises(WorkflowError):
            finish(r.pending["case_id"])
        assert effects(w, r)["mongo"]["decision_logs"] == 2
        assert effects(w, r)["attempts"] == ["invalid", "invalid"]


def test_urgent(w):
    r = w.start_workflow(
        Start(visit_id="V001", keys=["1"], replies=["Burning smell. Do not call me again."])
    )
    assert r.decision["contact_suppressed"]
    with pytest.raises(WorkflowError, match="safety"):
        w.resume_human_review(r.run, r.pending["token"], r.pending["case_id"], "operator", "OK")
    assert w.get_workflow_status(r.run) == r


@pytest.mark.parametrize("action", ["accept", "decline", "no_response", "stale"])
def test_approval(w, action):
    r = w.start_workflow(Start(visit_id="V007", keys=["3"], replies=[window(9)]))
    assert r.pending["options"] == [16]
    args = (r.run, r.pending["token"], r.pending["case_id"])
    with pytest.raises(WorkflowError):
        w.approve(*args, "accept", 11, "I accept 11:00-13:00")
    if action == "stale":
        for v in ["V002", "V003"]:
            w.start_workflow(Start(visit_id=v, keys=["3"], replies=[window(16)]))
    if action in {"accept", "stale"}:
        result = w.approve(*args, "accept", 16, "I accept 16:00-18:00")
    else:
        result = w.approve(*args, action)
    assert result.decision["resulting"]["slot"] == (16 if action == "accept" else 14)
    assert result.status == ("pending" if action in {"stale", "no_response"} else "completed")
    if action == "accept":
        assert len(reconcile_schedule(w, uuid4())["decisions"]) == 1


def test_supported(w):
    r = w.start_workflow(
        Start(
            visit_id="V001",
            keys=["1"],
            replies=["My AC is not cooling. How much does servicing cost?"],
        )
    )
    assert r.answers[0]["sources"] == ["ac"]
    for reply in ["I live near SBI Bank.", "Come between 2 and 4 PM."]:
        r = w.resume_customer_input(r.run, r.pending["token"], reply)
    assert r.history.count("rag") == 1 and len(r.answers) == 1
    assert effects(w, r)["mongo"]["extracted_details"] == 3


def test_failures(w, deps):
    assert w.start_workflow(Start(visit_id="missing")).status == "rejected"
    assert w.start_workflow(Start(visit_id="V001", customer_id="C002")).status == "rejected"
    deps["provider"].extract = Mock(side_effect=ExtractionError("timeout"))
    r = w.start_workflow(Start(visit_id="V001", keys=["1"], replies=["details"]))
    assert r.pending["category"] == "technical"
    w.limit = 1
    with pytest.raises(WorkflowError, match="execution_limit"):
        w.start_workflow(Start(visit_id="V002", keys=["2"]))


def test_recovery(w, monkeypatch):
    req = Start(visit_id="V001", keys=["2"])
    save = docs.save

    def fail(db, event):
        if isinstance(event, docs.Decision):
            raise AutoReconnect("offline")
        save(db, event)

    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", fail)
        with pytest.raises(WorkflowError):
            w.start_workflow(req)
    assert w.get_workflow_status(req.workflow_run_id).status == "recoverable"
    done = w.retry(req.workflow_run_id)
    assert done.decision["replayed"] and done.status == "completed"
    assert effects(w, done)["version"] == 2
    assert effects(w, done)["mongo"]["decision_logs"] == 1


def test_concurrent(w):
    req = Start(visit_id="V001", keys=["2"])
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(w.start_workflow, [req, req], timeout=25)
    assert a == b and effects(w, a)["attempts"] == ["cancel"]
    with pytest.raises(WorkflowError, match="conflicting"):
        w.start_workflow(req.model_copy(update={"keys": ["1"]}))


def test_batch(w):
    job = uuid4()
    data = scripts()
    data["V006"] = {}
    first = run_batch(w, job, data)
    second = run_batch(w, job, data)
    assert len({r["thread"] for r in first.workflows.values()}) == 10
    assert first.workflows == second.workflows == get_batch_summary(w, job).workflows
    assert second.reconciliation["replayed"]
    assert first.workflows["V006"]["pending"]["kind"] == "ivr"
    assert first.workflows["V010"]["status"] == "completed"
    assert all(k == r["visit"] for k, r in first.workflows.items())
    # C007 uses the opening from C002 before reconciliation. Only 14 remains.
    assert first.current == second.current and first.current["metrics"]["allocated"] == 1
    assert first.current["metrics"]["refilled"] == 2
    assert first.reconciliation["decisions"][0]["customer_id"] == "W001"


def test_crash_after_case(w, monkeypatch):
    from app.graph import workflow

    original = workflow.decide
    req = Start(visit_id="V001", keys=[None, None])

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("controlled crash before node returns")

    with monkeypatch.context() as patch:
        patch.setattr(workflow, "decide", crash)
        with pytest.raises(WorkflowError, match="storage_or_execution_failure"):
            w.start_workflow(req)
    result = w.retry(req.workflow_run_id)
    assert result.pending["kind"] == "human" and result.decision["replayed"]
    counts = effects(w, result)
    assert counts["mongo"]["handoff_events"] == counts["mongo"]["decision_logs"] == 1
    assert counts["attempts"] == ["no_answer", "no_answer"]


def test_error_checkpoint(w, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(
            w.graph.checkpointer, "get_tuple", Mock(side_effect=RuntimeError("private"))
        )
        with pytest.raises(WorkflowError, match="^storage_or_execution_failure$"):
            w.start_workflow(Start(visit_id="V001", keys=["2"]))


def test_bad_route(w, monkeypatch):
    from app.graph import workflow

    original = workflow.run_turn

    def malformed(*args, **kwargs):
        return original(*args, **kwargs).model_copy(update={"next_route": "invented"})

    monkeypatch.setattr(workflow, "run_turn", malformed)
    result = w.start_workflow(Start(visit_id="V001", keys=["1"], replies=[window(9)]))
    assert result.status == "rejected" and result.decision is None


def test_retrieval_failure(w, deps):
    deps["search"].search.side_effect = OSError("unavailable")
    r = w.start_workflow(
        Start(visit_id="V001", keys=["1"], replies=["How much will the repair cost?"])
    )
    assert r.pending["category"] == "technical"
    assert r.answers[0]["status"] == "technical_failure"


def test_repeated_question(w):
    q = "My AC is not cooling. How much does servicing cost?"
    r = w.start_workflow(Start(visit_id="V001", keys=["1"], replies=[q, q]))
    assert r.history.count("rag") == 2 and r.answers[-1]["status"] == "limit"
    assert r.pending["kind"] == "human"


def test_resume_wrong_thread(w):
    a, b = [w.start_workflow(Start(visit_id=v, keys=[None, None])) for v in ["V001", "V002"]]
    with pytest.raises(WorkflowError, match="stale_interrupt"):
        w.resume_human_review(a.run, b.pending["token"], b.pending["case_id"], "reviewer", "OK")
    assert w.get_workflow_status(a.run) == a


def test_negated_time(w):
    r = w.start_workflow(
        Start(
            visit_id="V001",
            keys=["1"],
            replies=["It leaks near City Mall. Come not 09:00-11:00"],
        )
    )
    assert r.status == "pending" and not r.decision["booking_changed"]
