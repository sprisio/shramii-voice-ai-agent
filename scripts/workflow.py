"""Offline extraction fixtures and local FAISS only. Use a fresh cohort UUID."""

import argparse
import json
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from langsmith import tracing_context

from app.core.clock import BusinessClock
from app.core.config import Settings
from app.graph.batch import get_batch_summary, reconcile_schedule, run_batch
from app.graph.checkpoint import checkpoints
from app.graph.service import Start, Workflow, WorkflowError
from app.rag.index import Search
from app.repositories import relational as repo
from app.services.fixture_extraction import VAGUE
from scripts.call_simulator import demo
from scripts.decision import CASES, MANDATORY, Example, window


@contextmanager
def runtime(cohort):
    settings = Settings()
    clock = BusinessClock()
    with (
        tracing_context(enabled=False),
        demo(settings, clock.tomorrow(), isolated_id=cohort) as (factory, db),
        checkpoints(factory.kw["bind"]) as saver,
    ):
        yield Workflow(
            saver,
            factory=factory,
            db=db,
            clock=clock,
            settings=settings,
            search=Search(),
            provider=Example(),
        )


def scripts():
    return {
        ref: dict(keys=k, replies=r)
        for ref, k, r in [
            CASES[name] for name in ["A", "B", "M1", "H", "G", "M4", "D", "E", "F", "I"]
        ]
    }


def effects(w, result):
    with w.factory() as s:
        v = repo.visit(s, result.visit)
        a = next((x for x in repo.schedule(s, v.visit_date) if x.visit_id == v.id), None)
        return dict(
            attempts=[x.response for x in repo.attempts(s, run=result.run)],
            status=v.status,
            version=v.version,
            suppressed=repo.customer(s, v.customer_id).do_not_call,
            position=[a.technician_id, a.slot_id] if a else None,
            mongo={
                name: w.db[name].count_documents({"visit_id": v.id})
                for name in [
                    "call_transcripts",
                    "extracted_details",
                    "retrieval_events",
                    "decision_logs",
                    "handoff_events",
                ]
            },
        )


def verify(w, cohort):
    data = {}
    for i, name in enumerate(MANDATORY, 1):
        ref, keys, replies = CASES[name]
        req = Start(
            visit_id=ref, workflow_run_id=uuid5(cohort, name), keys=keys, replies=replies
        )
        r = w.start_workflow(req)
        data[f"M{i}"] = dict(
            inputs=req.model_dump(mode="json"),
            result=r.model_dump(mode="json"),
            effects=effects(w, r),
        )
    for name, ref, replies in [
        ("clarified", "V001", [VAGUE, window(9)]),
        ("success", "V002", [window(9)]),
    ]:
        r = w.start_workflow(Start(visit_id=ref, keys=["1"], replies=replies))
        data[name] = dict(
            inputs=replies, result=r.model_dump(mode="json"), effects=effects(w, r)
        )
    return data


def execute(w, a):
    if a.action == "diagram":
        return w.graph.get_graph().draw_mermaid()
    if a.action == "verify":
        return verify(w, a.cohort)
    if a.action == "batch":
        return run_batch(w, a.run, scripts()).model_dump(mode="json")
    if a.action == "summary":
        return get_batch_summary(w, a.run).model_dump(mode="json")
    if a.action == "reconcile":
        return reconcile_schedule(w, a.run)
    if a.action == "start":
        result = w.start_workflow(
            Start(
                workflow_run_id=a.run,
                visit_id=a.visit,
                keys=[None if k == ":silence" else k for k in a.keys],
                replies=a.replies,
            )
        )
    elif a.action == "status":
        result = w.get_workflow_status(a.run)
    elif a.action == "retry":
        result = w.retry(a.run)
    elif a.action == "customer":
        result = w.resume_customer_input(
            a.run, a.token, None if a.reply == ":silence" else a.reply
        )
    elif a.action == "approve":
        result = w.approve(a.run, a.token, a.case, a.choice, a.slot, a.reply)
    else:
        result = w.resume_human_review(a.run, a.token, a.case, a.operator, a.reason)
    return dict(result=result.model_dump(mode="json"), effects=effects(w, result))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "action",
        choices=(
            "start status retry customer human approve batch summary reconcile verify diagram"
        ).split(),
    )
    p.add_argument("--cohort", type=UUID, required=True)
    p.add_argument("--run", type=UUID)
    p.add_argument("--keys", nargs="*", default=[])
    p.add_argument("--replies", nargs="*", default=[])
    for field in ("visit", "token", "case", "operator", "reason", "choice", "reply"):
        p.add_argument("--" + field)
    p.add_argument("--slot", type=int)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    if a.action == "customer" and a.reply is None:
        p.error("Supply --reply or explicit :silence")
    if not a.run and a.action in {"start", "batch", "reconcile"}:
        a.run = uuid4()
    if not a.run and a.action not in {"verify", "diagram"}:
        p.error("Supply --run")
    try:
        with runtime(a.cohort) as w:
            data = execute(w, a)
        value = (
            data
            if isinstance(data, str)
            else json.dumps(
                dict(cohort=str(a.cohort), mode="offline fixture + local FAISS", data=data),
                indent=2,
            )
        )
        if a.output:
            a.output.write_text(value + "\n", encoding="utf8")
        else:
            print(value)
    except WorkflowError as exc:
        p.error(str(exc))
    except Exception as exc:
        p.error("Workflow unavailable or invalid input (" + type(exc).__name__ + ")")


if __name__ == "__main__":
    main()
