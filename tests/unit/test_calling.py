from datetime import date, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.agents.calling import MENU, interpret, outcome, validate_target
from app.core.config import Settings
from app.db.models import Customer, Visit
from app.schemas.calling import CallRequest, CallResult
from app.services.contact import is_opt_out
from app.services.simulation import Scripted, SimulationError, Terminal

DAY = date(2030, 1, 1)


@pytest.mark.parametrize(
    "raw,intent,route",
    [
        ("1", "confirm", "detail_agent"),
        ("2", "cancel", "decision_agent"),
        ("3", "reschedule", "detail_agent"),
        (" 1\t", "confirm", "detail_agent"),
        ("Do not call me again", "opt_out", "end"),
    ],
)
def test_choices(raw, intent, route):
    request = CallRequest(visit_id="V001")
    assert interpret(raw) == intent
    result = outcome(request, "C001", 1, intent, 2)
    assert result.next_route == route and result.workflow_run_id == request.workflow_run_id
    assert result.final_response and result.attempts_used == 1
    assert CallResult.model_validate_json(result.model_dump_json()) == result
    if raw == "2":
        assert "request" in result.final_response and "cancelled" not in result.final_response


@pytest.mark.parametrize(
    "raw",
    [
        "7",
        "12",
        "01",
        "1.0",
        "a1",
        "1!",
        "",
        " ",
        "Do not cancel my appointment",
        "I said stop calling me yesterday",
        "stop calling me later",
    ],
)
def test_wrong_keys(raw):
    assert not is_opt_out(raw)
    assert interpret(raw) == "invalid"
    assert outcome(CallRequest(visit_id="V001"), "C001", 1, "invalid", 2) is None


@pytest.mark.parametrize(
    "phrase",
    [
        "Do not call me again.",
        "STOP calling me!",
        " Don’t call me again ",
        "Please do not call me",
        "मुझे दोबारा कॉल मत करना।",
        "Mujhe dobara call mat karna",
        "‘DO NOT CALL ME AGAIN’",
    ],
)
def test_stop(phrase):
    assert interpret(phrase) == "opt_out"


@pytest.mark.parametrize("last", ["invalid", "no_answer"])
def test_exhaustion(last):
    final = outcome(CallRequest(visit_id="V001"), "C001", 2, last, 2)
    assert final.requires_follow_up and final.next_route == "decision_agent"
    assert (final.final_response is None) == (last == "no_answer")


@pytest.mark.parametrize("limit", [-1, 2])
def test_retry_settings(limit):
    with pytest.raises(ValidationError):
        Settings(call_max_retries=limit)


def test_scripts_and_terminal(monkeypatch):
    script = Scripted([None])
    assert script.ask(MENU, 1) is None
    with pytest.raises(SimulationError):
        script.ask(MENU, 2)
    monkeypatch.setattr("builtins.input", lambda _: ":silence")
    assert Terminal().ask(MENU, 1) is None
    assert MENU == "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."


@pytest.mark.parametrize(
    "problem",
    ["missing", "absent_customer", "mismatch", "cancelled", "review", "confirmed", "other_day"],
)
def test_ineligible(problem):
    visit = Visit(
        id="V001",
        status=problem if problem in {"cancelled", "review", "confirmed"} else "booked",
        customer_id="C001",
        visit_date=DAY + timedelta(days=problem == "other_day"),
    )
    request = CallRequest(
        visit_id="V001", customer_id="C002" if problem == "mismatch" else "C001"
    )
    with pytest.raises(ValueError):
        validate_target(
            request,
            None if problem == "missing" else visit,
            None if problem == "absent_customer" else Customer(id="C001"),
            DAY,
        )


def test_invalid_contract():
    for bad in ["bad", UUID(int=0)]:
        with pytest.raises(ValidationError):
            CallRequest(workflow_run_id=bad, visit_id="V001")
    result = outcome(CallRequest(visit_id="V001"), "C001", 0, None, 2)
    assert result.contact_suppressed and not result.attempts_used
    with pytest.raises(ValidationError):
        CallResult.model_validate({**result.model_dump(), "next_route": "schedule_now"})
