from uuid import uuid4

import pytest
from pymongo.errors import DuplicateKeyError

from app.repositories import documents as docs
from app.repositories import relational as repo


def test_collections(documents):
    assert documents.command("ping")["ok"] == 1
    assert set(documents.list_collection_names()) == set(docs.COLLECTIONS.values())
    for name in docs.COLLECTIONS.values():
        indexes = documents[name].index_information()
        assert {"workflow_run_id_1_created_at_-1", "visit_id_1_created_at_-1"} <= indexes.keys()
    assert "resolution_status_1_created_at_-1" in documents.handoff_events.index_information()
    assert "human_handoff_1_created_at_-1" in documents.decision_logs.index_information()


def test_conversation(documents, session):
    run = uuid4()
    visit = repo.visit(session, "V002")
    repo.append_attempt(session, visit.id, run, 1, "1", "confirm", "recorded")
    session.commit()
    ids = dict(workflow_run_id=run, visit_id=visit.id, customer_id=visit.customer_id)
    messages = ["फ्रिज ठंडा नहीं कर रहा है।", "Fridge thanda nahi hai"]
    transcript = docs.Transcript(
        event_id=uuid4(), **ids, attempt_number=1, language="mixed", messages=messages
    )
    docs.save(documents, transcript)
    with pytest.raises(DuplicateKeyError):
        docs.save(documents, transcript)
    row = docs.records(documents, docs.Transcript, run=run)[0]
    call = repo.attempts(session, run=run)[0]
    assert row["messages"] == messages
    assert row["workflow_run_id"] == str(call.workflow_run_id)
    assert row["visit_id"] == call.visit_id and row["customer_id"] == "C002"
    assert row["created_at"].tzinfo is not None
    assert not docs.records(documents, docs.Transcript, run=uuid4())
    data = {"landmark": "मंदिर", "slot": 9, "problem": None}
    docs.save(
        documents,
        docs.Details(event_id=uuid4(), **ids, extracted=data, validation_status="incomplete"),
    )
    assert docs.records(documents, docs.Details, visit=visit.id)[0]["extracted"] == data


def test_decision_filter(documents):
    for urgent in [False, True]:
        ids = dict(
            workflow_run_id=uuid4(),
            visit_id="V008" if urgent else "V001",
            customer_id="C008" if urgent else "C001",
        )
        info = dict(reason="Synthetic example", priority="urgent" if urgent else "normal")
        docs.save(
            documents,
            docs.Decision(
                event_id=uuid4(),
                **ids,
                **info,
                decision="review" if urgent else "booked",
                human_handoff=urgent,
            ),
        )
        if urgent:
            docs.save(documents, docs.Handoff(event_id=uuid4(), **ids, **info, category="test"))
    assert not docs.records(documents, docs.Decision, visit="V001")[0]["human_handoff"]
    assert docs.records(documents, docs.Decision, visit="V008")[0]["human_handoff"]
    assert docs.human_cases(documents) == [
        {
            "workflow_run_id": str(ids["workflow_run_id"]),
            "visit_id": "V008",
            "resolution_status": "pending",
            **info,
        }
    ]
