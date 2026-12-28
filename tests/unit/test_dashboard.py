from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from frontend.api_client import Client, Problem
from frontend.components import slot
from frontend.views.operations import metrics, tag, waiting_rows


@pytest.mark.parametrize("code", [400, 401, 403, 404, 409, 422, 500, 503])
def test_errors(code):
    def reply(req):
        assert req.headers["Authorization"] == "Bearer secret"
        return httpx.Response(code, json={"error": "sensitive"})

    api = Client("http://localhost", "secret", httpx.MockTransport(reply))
    with pytest.raises(Problem) as exc:
        api.operator("/reviews")
    assert "sensitive" not in str(exc.value)


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout, ValueError])
def test_network(error):
    def fail(req):
        raise error("secret")

    with pytest.raises(Problem) as exc:
        Client("http://localhost", None, httpx.MockTransport(fail)).request("/ready")
    assert "secret" not in str(exc.value)


def test_access():
    api = Client(
        "http://localhost", None, httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    )
    assert api.request("/visits") == []
    with pytest.raises(Problem):
        api.operator("/reviews")


def test_metrics():
    assert tag({"urgent": False, "visit": "V003", "review": True}) == ("Review hold", "amber")
    cards = metrics({"utilization": 50, "available": 3}, 6)
    assert [v for _, v, *_ in cards] == [6, None, None, 3, "50%", None]
    assert tag({"urgent": True}) == ("Safety hold", "red")
    assert tag({"urgent": False, "visit": None})[0] == "Available"
    assert slot(9) == "09:00-11:00"


def test_queue():
    queue = [
        dict(position=1, customer_id="W", appliance="AC", windows=[9, 14], status="allocated")
    ]
    assert waiting_rows(queue) == [(1, "W", "AC", "09:00-11:00, 14:00-16:00", "Allocated")]


def test_invalid_response():
    api = Client(
        "http://localhost", None, httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    )
    with pytest.raises(Problem):
        api.request("/ready")


APP = Path(__file__).resolve().parents[2] / "frontend" / "app.py"


def click(a, text):
    next(b for b in a.button if b.label == text).click().run()
    assert not a.exception and not a.error


@pytest.fixture
def ui(monkeypatch):
    requests = []
    day = "2026-12-28"
    run = str(uuid4())
    visits = [
        dict(
            customer_id="C" + i,
            visit_id=i,
            suppressed=False,
            appliance="AC",
            status="booked",
            day=day,
        )
        for i in ["V001", "V002"]
    ]
    case = dict(
        case_id="case",
        workflow_run_id=run,
        priority="normal",
        category="invalid",
        reason="Invalid",
        resolution_status="pending",
        customer_id="CV002",
        visit_id="V002",
        created_at="2026-12-27T00:00:00Z",
    )
    workflow = dict(
        run=run,
        visit="V002",
        history=["calling_agent"],
        stage="calling_agent",
        pending={"kind": "ivr", "token": "first", "prompt": "Press 1"},
        status="pending",
        decision=None,
        answers=[],
        error=None,
    )

    def fake(req):
        path = req.url.path
        if req.method == "POST":
            requests.append(path)
            if path.endswith("/input"):
                workflow["pending"] = {
                    "kind": "human",
                    "case_id": "case",
                    "reason": "Invalid",
                    "token": "second",
                }
            if path.endswith("/resolve"):
                case["resolution_status"] = "resolved"
                workflow.update(pending=None, status="completed")
        resources = {
            "/ready": dict(ready=True, provider="fixture", tracing_enabled=False),
            "/schedule": dict(
                day=day, metrics=dict(occupied=0, available=3, waiting=0), positions=[]
            ),
            "/visits": visits,
            "/visits/V002": visits[1],
            "/reviews": [case],
            "/reviews/case": case,
            "/knowledge/ask": dict(
                question="Repair price?",
                answer="Requires diagnosis",
                supported=False,
                provider="fixture",
                human_review=True,
                reason="unknown",
                status="unsupported",
                hits=[],
                sources=[],
            ),
            "/trace/" + run: dict(
                run=run,
                status="pending",
                history=[],
                error=None,
                executions=[],
                reason=None,
                case_id=None,
                decision=None,
                sources=[],
            ),
        }
        if path.endswith("/conversation"):
            return httpx.Response(200, json=dict(messages=[], fields={}))
        if path.startswith("/workflows"):
            return httpx.Response(200, json=workflow)
        return httpx.Response(200, json=resources[path])

    monkeypatch.setattr(
        "frontend.config.configuration",
        lambda: ("http://localhost", "mock", httpx.MockTransport(fake)),
    )
    return AppTest.from_file(str(APP), default_timeout=10).run(), requests, run


def test_navigation_and_resume(ui):
    a, posts, run = ui
    assert a.session_state["mode"] == "fixture"
    click(a, "Call Simulator")
    a.selectbox[1].select("V002").run()
    assert a.session_state["selected_visit"] == "V002"
    click(a, "Start simulated call")
    click(a, "Refresh")
    assert posts == ["/workflows"]
    click(a, "Invalid key · 7")
    click(a, "Human Review")
    a.text_input[0].input("Checked")
    click(a, "Record review")
    click(a, "Refresh")
    assert a.session_state["resolved"]["status"] == "completed"
    assert len(posts) == 3 and posts[-1].endswith("/resolve")
    click(a, "Execution Traces")
    click(a, "Use last workflow")
    assert a.session_state["trace_id"] == run


def test_knowledge(ui):
    a, posts, _ = ui
    click(a, "Knowledge Base")
    click(a, "Find answer")
    click(a, "Refresh")
    assert posts == ["/knowledge/ask"]
    assert a.warning and not a.session_state["answer"]["supported"]
