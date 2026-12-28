"""Real disposable SQL and MongoDB, injected retrieval and generation."""

from unittest.mock import Mock

import pytest
from pymongo.errors import AutoReconnect

from app.agents.calling import run_call
from app.agents.detail import RecoveryRequired, run_turn
from app.core.clock import BusinessClock
from app.db.connections import sessions
from app.db.seed import seed
from app.rag.index import Hit, corpus
from app.rag.workflow import resolve
from app.repositories import documents as docs
from app.repositories import relational as repo
from app.schemas.calling import CallRequest
from app.services.fixture_extraction import FixtureProvider
from app.services.simulation import Scripted
from scripts.rag import COMBINED, M7


@pytest.fixture
def scenario(engine, documents, local, day):
    factory = sessions(engine)

    def snapshot(s):
        return (
            [(a.id, a.technician_id, a.slot_id) for a in repo.schedule(s, day)],
            [(v.id, v.status, v.version) for v, c in repo.visits(s, day)],
        )

    with factory.begin() as s:
        seed(s, day)
        original = snapshot(s)
    ctx = dict(factory=factory, db=documents, clock=BusinessClock())

    def start(visit):
        call = run_call(CallRequest(visit_id=visit), Scripted(["1"]), settings=local, **ctx)

        def detail(number, text):
            return run_turn(call, number, text, provider=FixtureProvider(), **ctx)

        return detail

    doc = next(d for d in corpus() if d.document_id == "ac")
    search = Mock()
    search.search.return_value = [Hit(document=doc, rank=1, score=0.8)]
    yield start, dict(search=search, db=documents, factory=factory), doc
    with factory() as s:
        assert snapshot(s) == original


def test_recovery_and_continuation(scenario, monkeypatch):
    start, args, doc = scenario
    detail = start("V001")
    state = detail(1, COMBINED)
    with pytest.raises(ValueError, match="pending"):
        detail(2, "I live near SBI Bank.")
    model = Mock(model="fake")
    model.invoke.return_value = (
        dict(
            answer=doc.content,
            answer_supported=True,
            supporting_document_ids=["ac"],
            requires_human_review=False,
            reason="ok",
        ),
        {},
    )
    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("controlled")))
        with pytest.raises(RecoveryRequired):
            resolve(state, gemini=model, **args)
    saved = resolve(state, gemini=model, **args)
    assert saved == resolve(state, gemini=model, **args)
    model.invoke.assert_called_once()
    with pytest.raises(ValueError, match="Conflicting"):
        resolve(state, **args)
    records = docs.records(args["db"], docs.Retrieval, run=state.workflow_run_id)
    assert len(records) == 1 and records[0]["result"] == saved.result.model_dump(mode="json")
    assert saved.state.next_route == "detail_agent"
    assert detail(2, "I live near SBI Bank.").collected.problem == "not cooling"
    final = detail(3, "Come between 2 and 4 PM.")
    assert final.next_route == "decision_agent" and final.collected.landmark == "SBI Bank"


def test_m7(scenario):
    start, args, _ = scenario
    detail = start("V009")
    prior = detail(1, "My AC is not cooling.")
    state = detail(2, M7)
    turn = resolve(state, **args)
    assert turn.state.collected == prior.collected
    assert turn.state.effective_intent == prior.effective_intent
    assert turn.state.clarifications == prior.clarifications
    assert turn.state.human_handoff and turn.result.reason == "unknown_repair"
    assert not docs.human_cases(args["db"])
    with pytest.raises(ValueError, match="ended"):
        detail(3, M7)


def test_repeat(scenario):
    start, args, _ = scenario
    detail = start("V002")
    assert resolve(detail(1, COMBINED), **args).result.answer_supported
    assert resolve(detail(2, COMBINED), **args).result.status == "limit"
    args["search"].search.assert_called_once()


@pytest.mark.parametrize(
    "visit,text",
    [
        ("V003", "There are sparks. AC service price?"),
        ("V010", "Do not call me again. AC service price?"),
    ],
)
def test_priority(scenario, visit, text):
    start, args, _ = scenario
    state = start(visit)(1, text)
    assert state.next_route in {"human_handoff", "end"}
    with pytest.raises(ValueError, match="ordinary"):
        resolve(state, **args)
    args["search"].search.assert_not_called()
