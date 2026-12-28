"""Exercise Uvicorn on an OS-assigned loopback socket. No external model traffic."""

import json
import socket
from pathlib import Path
from threading import Thread
from time import sleep
from uuid import uuid4

import httpx
import uvicorn

from app.core.config import Settings
from app.main import create_app
from scripts.decision import window


def exercise(client, token, batch):
    checks = {}

    def request(method, path, expected=200, auth=False, **data):
        headers = {"Authorization": "Bearer " + token} if auth else {}
        r = client.request(method, path, headers=headers, json=data or None)
        checks[f"{method} {path} {auth}"] = r.status_code
        assert r.status_code == expected, (path, r.status_code)
        assert token not in r.text and r.headers.get("x-request-id")
        return r.json() if path != "/docs" else None

    request("GET", "/health")
    assert request("GET", "/ready")["ready"]
    request("GET", "/docs")
    assert "/workflows" in request("GET", "/openapi.json")["paths"]
    if batch:
        job = str(uuid4())
        info = request("POST", "/batches", auth=True, operation_id=job)
        assert request("GET", "/batches/" + job, auth=True) == info
        assert info["counts"]["failed"] == 0 and info["metrics"]["allocated"] == 1
        request("POST", "/schedule/reconcile", auth=True, operation_id=str(uuid4()))
        return dict(checks=checks, batch=info, schedule=request("GET", "/schedule")["metrics"])
    for path in ("/technicians", "/visits", "/visits/V001", "/waiting-list"):
        request("GET", path)
    run = str(uuid4())
    path = "/workflows/" + run
    r = request("POST", "/workflows", visit_id="V001", workflow_run_id=run, keys=["1"])
    assert request("GET", path)["status"] == "pending"
    r = request("POST", path + "/input", token=r["pending"]["token"], reply=window(9))
    assert request("GET", path + "/result")["status"] == "completed"
    trace = request("GET", "/trace/" + run, auth=True)
    assert trace["history"] == r["history"]
    second = str(uuid4())
    held = request(
        "POST", "/workflows", visit_id="V002", workflow_run_id=second, keys=["7", "7"]
    )
    pending = held["pending"]
    case = pending["case_id"]
    request("GET", "/reviews", auth=True)
    request("GET", "/reviews/" + case, auth=True)
    fields = dict(operator="reviewer", case_id=case, token=pending["token"], reason="Reviewed")
    resolve = "/workflows/" + second + "/resolve"
    request("POST", resolve, 401, **fields)
    resolved = request("POST", resolve, auth=True, **fields)
    assert resolved["status"] == "completed"
    answer = request("POST", "/knowledge/ask", question="What is the AC servicing charge?")
    assert answer["supported"] and answer["sources"] == ["ac"]
    assert request("POST", "/knowledge/ask", question="How much will the repair cost?")[
        "human_review"
    ]
    return dict(
        checks=checks,
        confirmation=r["decision"]["reason"],
        review=resolved["decision"]["reason"],
        trace=trace["history"],
        answer=answer["answer"],
        schedule=request("GET", "/schedule")["metrics"],
    )


def verify(batch):
    settings = Settings(api_cohort=uuid4(), langsmith_tracing=False, api_provider="fixture")
    token = settings.operator_token.get_secret_value()
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), log_level="error", access_log=False)
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                sleep(0.1)
            assert server.started
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=120, trust_env=False
            ) as client:
                return dict(
                    port=port, cohort=str(settings.api_cohort), **exercise(client, token, batch)
                )
        finally:
            server.should_exit = True
            thread.join(20)
            assert not thread.is_alive()


if __name__ == "__main__":
    data = [verify(False), verify(True)]
    Path("docs/HTTP_EVIDENCE.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf8"
    )
    print("Uvicorn stopped. Checks:", [len(item["checks"]) for item in data])
