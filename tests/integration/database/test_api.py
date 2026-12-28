"""Real compiled workflow and disposable stores. No network model providers."""

from contextlib import contextmanager
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import AutoReconnect

from app.core.clock import BusinessClock
from app.db.connections import sessions
from app.db.seed import seed
from app.graph.checkpoint import checkpoints
from app.graph.service import Workflow
from app.main import create_app
from app.rag.index import Hit, corpus
from app.services.observability import Observer
from scripts.decision import Example, window
from scripts.verify_traces import inject


@pytest.fixture
def client(local, fresh_engine, day, documents):
    token = uuid4().hex
    settings = local.model_copy(
        update={
            "api_provider": "fixture",
            "langsmith_tracing": False,
            "langsmith_api_key": None,
            "gemini_api_key": None,
            "gemini_model": None,
        }
    )
    from pydantic import SecretStr

    settings.operator_token = SecretStr(token)
    factory = sessions(fresh_engine)
    with factory.begin() as s:
        seed(s, day)
    search = Mock()
    search.index.ntotal = 18
    search.search.return_value = [
        Hit(document=r, score=0.9, rank=1) for r in corpus() if r.document_id == "ac"
    ]

    @contextmanager
    def open_runtime(s):
        with checkpoints(fresh_engine) as saver:
            yield Workflow(
                saver,
                factory=factory,
                db=documents,
                clock=BusinessClock(),
                settings=s,
                provider=Example(),
                search=search,
                observer=Observer(documents, s),
            )

    with TestClient(create_app(settings, open_runtime)) as c:
        c.auth_header = {"Authorization": "Bearer " + token}
        yield c


def begin(client, visit="V001", keys=None, replies=None):
    body = dict(
        visit_id=visit, workflow_run_id=str(uuid4()), keys=keys or [], replies=replies or []
    )
    response = client.post("/workflows", json=body)
    assert response.status_code == 200, response.text
    return body, response.json()


def test_ready(client):
    assert client.get("/docs").status_code == 200
    assert "/workflows" in client.get("/openapi.json").json()["paths"]
    r = client.get("/ready")
    assert r.status_code == 200 and not r.json()["tracing_configured"]
    assert r.headers["x-request-id"]
    for path, n in [("visits", 10), ("waiting-list", 4), ("technicians", 3)]:
        assert len(client.get("/" + path).json()) == n
    client.app.state.get_runtime().search.index.ntotal = 0
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_start(client):
    req, r = begin(client, keys=["1"], replies=[window(9)])
    assert r["status"] == "completed"
    context = f"/workflows/{r['run']}/conversation"
    assert client.get(context).status_code == 401
    detail = client.get(context, headers=client.auth_header).json()
    assert detail["fields"]["landmark"] == "City Mall"
    assert any(window(9) in line for line in detail["messages"])
    assert not client.get("/visits/V001").json()["suppressed"]
    queue = client.get("/waiting-list?include_allocated=true").json()
    assert queue[0]["windows"] and queue[0]["status"] == "waiting"
    assert client.post("/workflows", json=req).json() == r
    assert client.get("/workflows/" + r["run"] + "/result").json() == r
    assert client.post("/workflows", json={**req, "keys": ["2"]}).status_code == 409
    assert client.post("/workflows", json={**req, "visit_id": "unknown"}).status_code == 404
    assert client.get("/workflows/" + str(uuid4())).status_code == 404
    err = client.post("/workflows", json={**req, "decision": "private"})
    assert err.status_code == 422 and "private" not in err.text
    assert client.post("/workflows", json={**req, "replies": ["a" * 801]}).status_code == 422


def test_interact(client):
    _, r = begin(client, keys=["1"])
    path = "/workflows/" + r["run"]
    assert client.get(path + "/result").status_code == 409
    data = {"token": r["pending"]["token"], "reply": window(9)}
    assert client.post(path + "/input", json=data).json()["status"] == "completed"
    assert client.post(path + "/input", json=data).status_code == 409


def test_review(client):
    _, r = begin(client, keys=["7", "7"])
    case = r["pending"]["case_id"]
    data = dict(
        token=r["pending"]["token"], case_id=case, operator="reviewer", reason="Reviewed"
    )
    path = "/workflows/" + r["run"] + "/resolve"
    assert client.post(path, json=data).status_code == 401
    h = client.auth_header
    assert (
        client.post(path, json={**data, "case_id": str(uuid4())}, headers=h).status_code == 409
    )
    assert client.get("/reviews/" + case, headers=h).json()["resolution_status"] == "pending"
    assert client.post(path, json=data, headers=h).json()["status"] == "completed"
    assert client.post(path, json=data, headers=h).status_code == 409
    assert len(client.get("/reviews?status=resolved&visit=V001", headers=h).json()) == 1
    assert client.get("/schedule").json()["positions"][0]["visit"] == "V001"


def test_batch(client):
    h = client.auth_header
    job = str(uuid4())
    payload = {"operation_id": job}
    assert client.get("/batches/" + job, headers=h).status_code == 404
    assert client.post("/batches", json=payload).status_code == 401
    result = client.post("/batches", json=payload, headers=h).json()
    assert result["counts"]["human"] == 6 and result["total"] == 10
    assert result["metrics"]["allocated"] == 1
    assert client.get("/batches/" + job, headers=h).json() == result
    for replay in (False, True):
        assert (
            client.post("/schedule/reconcile", json=payload, headers=h).json()["replayed"]
            == replay
        )


def test_rag(client):
    def query(q):
        return client.post("/knowledge/ask", json={"question": q})

    assert query("AC servicing price?").json()["sources"] == ["ac"]
    assert query("How much will the repair cost?").json()["human_review"]
    assert query(" ").status_code == 422
    client.app.state.get_runtime().search.search.side_effect = RuntimeError("private")
    response = query("AC servicing price?")
    assert response.status_code == 503 and "private" not in response.text


def test_traces(client, monkeypatch):
    h = client.auth_header
    assert client.get("/trace/bad", headers=h).status_code == 422
    assert client.get("/trace/" + str(uuid4()), headers=h).status_code == 404
    _, pending = begin(client)
    _, done = begin(client, "V002", ["2"])
    for r in (pending, done):
        data = client.get("/trace/" + r["run"], headers=h).json()
        assert data["status"] == r["status"] and not data["executions"][0]["submitted_run"]
    w = client.app.state.get_runtime()
    failed = inject(w)
    path = "/trace/" + str(failed.run)
    result = client.get(path, headers=h)
    assert result.json()["error"] == "TimeoutError" and "Simulated timeout" not in result.text
    w.db.workflow_traces.delete_one({"workflow_run_id": str(failed.run)})
    assert client.get(path, headers=h).json()["executions"] == []
    monkeypatch.setattr(
        type(w.db.workflow_traces), "find", Mock(side_effect=AutoReconnect("private"))
    )
    assert client.get(path, headers=h).status_code == 503
