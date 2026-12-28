"""Explicit runs only. Never serialize function arguments, model prompts or exceptions."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID

from langgraph.errors import GraphInterrupt
from langsmith import Client
from langsmith.run_trees import RunTree

_active = ContextVar("telemetry", default=None)


def client_for(settings):
    if settings.langsmith_tracing and settings.langsmith_api_key:
        try:
            return Client(
                api_key=settings.langsmith_api_key.get_secret_value(),
                api_url=settings.langsmith_endpoint,
                auto_batch_tracing=False,
                timeout_ms=5000,
                omit_traced_runtime_info=True,
            )
        except Exception:
            return None


@contextmanager
def span(name, kind="chain"):
    current = _active.get()
    if current is None:
        yield {}
        return
    stages, parent = current
    entry = dict(name=name, kind=kind, parent=parent, start=datetime.now(UTC), status="ok")
    stages.append(entry)
    token = _active.set((stages, len(stages) - 1))
    start = perf_counter()
    try:
        yield entry
    except GraphInterrupt:
        entry["status"] = "pending"
        raise
    except Exception as exc:
        entry["status"] = "error"
        entry["error"] = "TimeoutError" if isinstance(exc, TimeoutError) else "operation_failed"
        raise
    finally:
        entry["ms"] = round((perf_counter() - start) * 1000, 3)
        entry["end"] = datetime.now(UTC)
        _active.reset(token)


def emit(client, project, metadata, events):
    """Create the actual LangSmith run tree with measured timestamps."""
    nodes = []
    if any(e.get("error") == "TimeoutError" for e in events) and events[0].get("error"):
        metadata = {**metadata, "failure_category": "timeout"}
    for e in events:
        kwargs = dict(
            name=e["name"], run_type=e["kind"], start_time=e["start"], inputs=metadata
        )
        node = (
            RunTree(**kwargs, client=client, project_name=project)
            if not nodes
            else nodes[e["parent"]].create_child(**kwargs)
        )
        node.end(
            outputs={
                k: e[k]
                for k in ("status", "ms", "documents", "usage_metadata", "attempt")
                if k in e
            },
            error=e.get("error"),
            end_time=e["end"],
            metadata=metadata,
        )
        nodes.append(node)
    for node in nodes:
        node.post()
    return str(nodes[0].id)


class Observer:
    def __init__(self, db, settings, client=None):
        self.db = db
        self.project = settings.langsmith_project
        self.client = client
        self.provider = settings.api_provider
        model = settings.gemini_model or ""
        self.model = (
            model
            if self.provider == "gemini" and re.fullmatch(r"gemini-[a-z0-9.-]+", model)
            else None
        )

    @contextmanager
    def operation(self, run, name, visit=None):
        events = []
        token = _active.set((events, None))
        metadata = dict(
            workflow_run_id=str(UUID(str(run))),
            provider=self.provider,
            model=self.model,
            visit=visit if re.fullmatch(r"V[0-9]{3}", visit or "") else None,
        )
        try:
            with span(name) as root:
                yield root
        finally:
            _active.reset(token)
            reference = None
            if self.client is not None:
                try:
                    reference = emit(self.client, self.project, metadata, events)
                except Exception:
                    pass
            try:
                self.db.workflow_traces.insert_one(
                    dict(
                        **metadata,
                        events=events,
                        submitted_run=reference,
                        created_at=events[0]["start"],
                    )
                )
            except Exception:
                pass


def local_trace(w, run):
    rows = list(
        w.db.workflow_traces.find({"workflow_run_id": str(run)}, {"_id": 0}).sort(
            "created_at", 1
        )
    )
    summary = w.get_workflow_status(run)
    d = summary.decision or {}
    return dict(
        run=run,
        status=summary.status,
        history=summary.history,
        reason=d.get("reason"),
        case_id=d.get("case_id"),
        decision=d.get("decision_type"),
        sources=[k for a in summary.answers for k in a["sources"]],
        error=summary.error or (rows[-1]["events"][0].get("error") if rows else None),
        executions=rows,
    )
