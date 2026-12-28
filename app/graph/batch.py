"""Snapshot once. Each visit owns a distinct durable thread."""

from uuid import UUID, uuid5

from pydantic import BaseModel

from app.graph.service import Start, Workflow, WorkflowError
from app.repositories import relational as repo
from app.services.batch import allocate, schedule


class Batch(BaseModel):
    job: UUID
    initial: dict
    workflows: dict[str, dict]
    reconciliation: dict | None = None
    current: dict


def reconcile_schedule(runtime: Workflow, operation: UUID):
    if runtime.observer:
        with runtime.observer.operation(operation, "schedule_reconciliation"):
            return allocate(
                operation, factory=runtime.factory, db=runtime.db, clock=runtime.clock
            )
    return allocate(operation, factory=runtime.factory, db=runtime.db, clock=runtime.clock)


def current(runtime):
    return schedule(factory=runtime.factory, db=runtime.db, clock=runtime.clock)


def run_batch(runtime: Workflow, job: UUID, scripts: dict[str, dict]) -> Batch:
    day = runtime.clock.tomorrow()
    initial = current(runtime)
    with runtime.factory.begin() as s:

        def capture():
            ids = [v.id for v, c in repo.visits(s, day) if v.status == "booked"]
            if len(ids) != 10 or set(ids) != set(scripts):
                raise WorkflowError("expected_ten_bookings")
            return dict(ids=ids, initial=initial)

        snapshot = repo.once(
            s,
            f"graph-batch:{job}",
            "graph_batch",
            {"day": day.isoformat(), "scripts": scripts},
            capture,
        )
    runs = {}
    for ref in snapshot["ids"]:
        try:
            req = Start(visit_id=ref, workflow_run_id=uuid5(job, ref), **scripts[ref])
            result = runtime.start_workflow(req)
            if result.status == "recoverable":
                result = runtime.retry(req.workflow_run_id)
            runs[ref] = result.model_dump(mode="json")
        except (WorkflowError, ValueError):
            runs[ref] = dict(status="failed", run=str(uuid5(job, ref)))
    result = reconcile_schedule(runtime, uuid5(job, "initial"))
    return Batch(
        job=job,
        initial=snapshot["initial"],
        workflows=runs,
        reconciliation=result,
        current=result["schedule"] or current(runtime),
    )


def get_batch_summary(runtime: Workflow, job: UUID) -> Batch:
    with runtime.factory() as s:
        record = repo.receipt(s, f"graph-batch:{job}")
        if not record:
            raise WorkflowError("unknown_batch")
        snapshot = record.result
    runs = {}
    for ref in snapshot["ids"]:
        try:
            runs[ref] = runtime.get_workflow_status(uuid5(job, ref)).model_dump(mode="json")
        except WorkflowError:
            runs[ref] = dict(status="failed", run=str(uuid5(job, ref)))
    return Batch(job=job, initial=snapshot["initial"], workflows=runs, current=current(runtime))
