"""Opt-in, private, isolated workflow verification. Never share a trace automatically."""

import argparse
import json
from pathlib import Path
from time import sleep
from unittest.mock import patch
from uuid import uuid4

from app.api.runtime import runtime
from app.core.config import Settings
from app.graph.service import Start, WorkflowError
from app.services.observability import local_trace
from scripts.workflow import effects


def timeout(*args, **kwargs):
    raise TimeoutError("Controlled test adapter timeout")


def inject(w):
    req = Start(visit_id="V003", keys=["1"], replies=["Simulated timeout"])
    with (
        patch("app.graph.workflow.run_turn", timeout),
        patch.object(w.observer, "provider", "controlled_timeout"),
        patch.object(w.observer, "model", None),
    ):
        try:
            w.start_workflow(req)
        except WorkflowError as exc:
            if str(exc) != "storage_or_execution_failure":
                raise
        else:
            raise AssertionError("Expected controlled error")
    summary = w.get_workflow_status(req.workflow_run_id)
    data = effects(w, summary)
    assert (
        data["version"] == 1 and data["status"] == "booked" and data["position"] == ["T003", 9]
    )
    assert data["attempts"] == ["confirm"] and not data["mongo"]["decision_logs"]
    return summary


def inspect_remote(w, data, failed):
    ref = data["executions"][-1]["submitted_run"]
    if not ref:
        return {"verified": False, "reason": "no_submission"}
    client = w.observer.client
    for _ in range(6):
        try:
            root = client.read_run(ref, load_child_runs=True)
            nodes = [root]
            for node in nodes:
                nodes.extend(node.child_runs or [])
            names = {n.name for n in nodes}
            expected = {e["name"] for e in data["executions"][-1]["events"]}
            if not expected <= names or bool(root.error) != failed:
                sleep(2)
                continue
            if failed and not any(n.error == "TimeoutError" for n in nodes[1:]):
                continue
            fields = json.dumps(
                [
                    (n.inputs, n.outputs, n.extra, n.error, n.events, n.serialized)
                    for n in nodes
                ],
                default=str,
            )
            if any(
                s in fields
                for s in [
                    "postgresql://",
                    "mongodb://",
                    "Authorization",
                    "api_key",
                    "City Mall",
                    "is not cooling",
                    "Simulated timeout",
                    "Users\\\\",
                ]
            ):
                return {"verified": False, "reason": "inspect_privacy"}
            result = dict(
                verified=True,
                trace_id=str(root.trace_id),
                children=sorted(names),
                error=root.error,
                public=False,
            )
            try:
                result["private_url"] = client.get_run_url(
                    run=root, project_name=w.observer.project
                )
            except Exception:
                pass
            return result
        except Exception:
            sleep(2)
    return {"verified": False, "reason": "readback_unconfirmed"}


def run(live):
    base = Settings()
    settings = Settings(
        api_provider="gemini" if live else "fixture",
        api_cohort=uuid4(),
        gemini_model=base.gemini_model or "gemini-3.1-flash-lite",
        langsmith_tracing=bool(base.langsmith_api_key),
        langsmith_project="shramii-voice-ai",
    )
    if live:
        settings.require_gemini()
    evidence = dict(
        cohort=str(settings.api_cohort),
        langsmith_configured=bool(base.langsmith_api_key),
        model=settings.gemini_model if live else None,
    )
    with runtime(settings) as w:
        if live:
            # The saved Phase 10 run already spent four of five authorized requests.
            w.generation.max_requests = 1
        w.search.load()
        failure = inject(w)
        attempts = {"controlled_timeout": failure}
        if live:
            reply = (
                "My AC is not cooling. I live near City Mall. Come 09:00-11:00. "
                "How much does AC servicing cost?"
            )
        else:
            reply = "It leaks near City Mall. Come 09:00-11:00"
        result = w.start_workflow(Start(visit_id="V001", keys=["1"], replies=[reply]))
        attempts["workflow"] = result
        if (
            live
            and result.status != "completed"
            and w.generation.requests < w.generation.max_requests
        ):
            attempts["simple"] = w.start_workflow(
                Start(
                    visit_id="V002",
                    keys=["1"],
                    replies=[
                        "My refrigerator is leaking. I live near City Mall. Come 09:00-11:00."
                    ],
                )
            )
        for key, item in attempts.items():
            trace = local_trace(w, item.run)
            remote = inspect_remote(w, trace, key == "controlled_timeout")
            evidence[key] = dict(trace=trace, effects=effects(w, item), remote=remote)
        evidence["requests"] = w.generation.requests if live else 0
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-gemini", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = run(args.live_gemini)
        args.output.write_text(
            json.dumps(result, indent=2, default=str) + "\n", encoding="utf8"
        )
        print(
            "Requests",
            result["requests"],
            "LangSmith configured",
            result["langsmith_configured"],
        )
    except Exception as exc:
        parser.error("Verification interrupted: " + type(exc).__name__)
