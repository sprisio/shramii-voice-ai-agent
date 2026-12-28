"""Pure decision precedence with synthetic typed state."""

from datetime import date
from uuid import uuid4

import pytest

from app.agents.calling import outcome
from app.schemas.calling import CallRequest
from app.schemas.decision import Request, Resolution
from app.schemas.detail import Collected, start
from app.services.decision_rules import REASONS, approved, policy

DAY = date(2031, 3, 15)


def example(intent="confirm"):
    call = outcome(CallRequest(visit_id="example"), "person", 2, intent, 2)
    d = None
    if call.next_route == "detail_agent":
        d = start(call, DAY)
        d.status = "ready"
        d.next_route = "decision_agent"
        d.missing_fields = []
        d.collected = Collected(
            problem="leak", landmark="park", preferred_time_text="9-11", preferred_slot=9
        )
    return Request(call=call, detail=d)


@pytest.mark.parametrize(
    "intent,slot,action",
    [
        ("confirm", 9, "confirm"),
        ("reschedule", 9, "confirm"),
        ("reschedule", 11, "move"),
        ("confirm", 11, "review"),
        ("cancel", 9, "cancel"),
        ("invalid", 9, "follow_up"),
        ("no_answer", 9, "follow_up"),
        ("opt_out", 9, "suppress"),
        (None, 9, "suppress"),
    ],
)
def test_actions(intent, slot, action):
    request = example(intent)
    kind, code = policy(request, DAY, slot, False)
    assert kind == action and len(REASONS[code].splitlines()) == 1
    assert policy(request, DAY, slot, True)[0] == "suppress"


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("urgency", "urgent", "safety"),
        ("urgency", "uncertain", "safety"),
        ("effective_intent", "unavailable", "unavailable"),
        ("human_handoff", True, "unclear"),
        ("error", "timeout", "technical"),
        ("requires_clarification", True, "unclear"),
        ("missing_fields", ["problem"], "missing_details"),
        ("customer_question", "why?", "question"),
    ],
)
def test_blockers(field, value, code):
    req = example()
    setattr(req.detail, field, value)
    assert policy(req, DAY, 9, field == "urgency") == ("review", code)


def test_invalid_date():
    req = example("reschedule")
    req.detail.collected.requested_date = "next Tuesday"
    assert policy(req, DAY, 16, False) == ("review", "wrong_date")


@pytest.mark.parametrize("text", ["9-11?", "not 9-11", "maybe 9-11", "9-11 or 14-16", "11-13"])
def test_approval(text):
    assert not approved(text, 9)


def test_no_inferred_acceptance():
    with pytest.raises(ValueError):
        Resolution(
            operation_id=uuid4(), case_id=uuid4(), operator="mock", reason="ok", action="accept"
        )
