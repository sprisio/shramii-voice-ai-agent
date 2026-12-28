from unittest.mock import Mock

import pytest
from pymongo.errors import AutoReconnect

from app.agents.calling import run_call
from app.agents.detail import RecoveryRequired, run_turn
from app.core.clock import BusinessClock
from app.db.connections import sessions
from app.db.seed import seed
from app.repositories import documents as docs
from app.repositories import relational as repo
from app.schemas.calling import CallRequest
from app.services.extraction import ExtractionError
from app.services.fixture_extraction import AWAY, HI, MIX, VAGUE, FixtureProvider
from app.services.simulation import Scripted


@pytest.fixture
def context(engine, documents, day):
    factory = sessions(engine)

    def snapshot(s):
        return (
            [(a.id, a.technician_id, a.slot_id) for a in repo.schedule(s, day)],
            [(v.id, v.status, v.version) for v, c in repo.visits(s, day)],
            [w.customer_id for w in repo.waiting(s, day)],
        )

    with factory.begin() as s:
        seed(s, day)
        before = snapshot(s)
    yield dict(factory=factory, db=documents, clock=BusinessClock())
    with factory() as s:
        assert snapshot(s) == before
    assert engine.pool.checkedout() == 0


@pytest.mark.parametrize("key,reply", [("1", HI), ("3", MIX)])
def test_continuity(context, local, key, reply):
    call = run_call(
        CallRequest(visit_id="V002"), Scripted(["7", key]), settings=local, **context
    )
    provider = FixtureProvider()
    provider.extract = Mock(wraps=provider.extract)
    result = run_turn(call, 1, reply, provider=provider, **context)
    assert result.workflow_run_id == call.workflow_run_id
    assert run_turn(call, 1, reply, provider=provider, **context) == result
    assert provider.extract.call_count == 1
    transcripts = docs.records(context["db"], docs.Transcript, run=call.workflow_run_id)
    assert len(transcripts) == 3 and transcripts[-1]["messages"][-1] == "Customer: " + reply
    details = docs.records(context["db"], docs.Details, run=call.workflow_run_id)
    assert len(details) == 1 and details[0]["extracted"] == result.model_dump(mode="json")
    assert details[0]["model_metadata"]["provider"] == "offline_fixture"
    with pytest.raises(ValueError, match="Conflicting"):
        run_turn(call, 1, "different", provider=provider, **context)


def test_intent_history(context, local):
    call = run_call(CallRequest(visit_id="V005"), Scripted(["1"]), settings=local, **context)
    first = run_turn(call, 1, AWAY, provider=FixtureProvider(), **context)
    second = run_turn(
        call,
        2,
        "Actually cancel tomorrow's appointment.",
        provider=FixtureProvider(),
        **context,
    )
    assert first.effective_intent == "unavailable" and second.effective_intent == "cancel"
    with context["factory"]() as s:
        assert repo.attempts(s, run=call.workflow_run_id)[0].response == "confirm"
    records = docs.records(context["db"], docs.Details, run=call.workflow_run_id)
    assert {r["extracted"]["effective_intent"] for r in records} == {"unavailable", "cancel"}


def test_stop_and_recovery(context, local, monkeypatch):
    call = run_call(CallRequest(visit_id="V010"), Scripted(["1"]), settings=local, **context)
    provider = FixtureProvider()
    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", Mock(side_effect=AutoReconnect("controlled")))
        with pytest.raises(RecoveryRequired):
            run_turn(call, 1, "Do not call me again.", provider=provider, **context)
    with context["factory"]() as s:
        assert repo.customer(s, "C010").do_not_call
    result = run_turn(call, 1, "Do not call me again.", provider=provider, **context)
    assert result.next_route == "end" and result.provider == "rules"
    assert len(docs.records(context["db"], docs.Transcript, run=call.workflow_run_id)) == 2


def test_retry_after_extraction_failure(context, local):
    call = run_call(CallRequest(visit_id="V001"), Scripted(["1"]), settings=local, **context)
    provider = FixtureProvider()
    provider.extract = Mock(side_effect=ExtractionError("timeout"))
    failure = run_turn(call, 1, HI, provider=provider, **context)
    assert failure.error == "timeout" and failure.next_route == "retry"
    assert run_turn(call, 2, HI, provider=FixtureProvider(), **context).status == "ready"
    records = docs.records(context["db"], docs.Details, run=call.workflow_run_id)
    assert {r["validation_status"] for r in records} == {"invalid", "valid"}


def test_repair_without_inference(context, local, monkeypatch):
    call = run_call(CallRequest(visit_id="V006"), Scripted(["1"]), settings=local, **context)
    provider = FixtureProvider()
    provider.extract = Mock(wraps=provider.extract)
    original = docs.save

    def fail_partial(db, event):
        if isinstance(event, docs.Details):
            raise AutoReconnect("controlled")
        original(db, event)

    with monkeypatch.context() as patch:
        patch.setattr(docs, "save", fail_partial)
        with pytest.raises(RecoveryRequired):
            run_turn(call, 1, VAGUE, provider=provider, **context)
    assert run_turn(call, 1, VAGUE, provider=provider, **context).requires_clarification
    assert provider.extract.call_count == 1
    assert len(docs.records(context["db"], docs.Transcript, run=call.workflow_run_id)) == 2
    assert (
        run_turn(
            call, 2, "Come between 2 and 4 PM.", provider=provider, **context
        ).collected.preferred_slot
        == 14
    )
