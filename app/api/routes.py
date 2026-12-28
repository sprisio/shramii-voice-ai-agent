"""Synchronous handlers run in FastAPI's worker pool."""

from secrets import compare_digest
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security
from fastapi.security import HTTPBearer
from sqlalchemy import select, text

from app.api import contracts as dto
from app.db.models import Approval, Waiting
from app.graph.batch import current, get_batch_summary, reconcile_schedule, run_batch
from app.graph.service import Start
from app.rag.answer import ask
from app.repositories import relational as repo
from app.services.observability import local_trace
from scripts.workflow import scripts

flow = APIRouter(prefix="/workflows", tags=["Customer workflows"])
catalog = APIRouter(tags=["Demo cohort"])
ops = APIRouter(tags=["Operator"])
bearer = HTTPBearer(auto_error=False)
auth = Security(bearer)


def operator(request: Request, credential=auth):
    token = request.app.state.settings.operator_token
    if (
        not token
        or not credential
        or not compare_digest(
            credential.credentials.encode(), token.get_secret_value().encode()
        )
    ):
        raise HTTPException(401, "operator_required")


def service(request: Request):
    return request.app.state.get_runtime()


def readiness(request: Request, response: Response) -> dto.Ready:
    """Configuration flags do not imply a live provider check."""
    s = request.app.state.settings
    checks = dict(postgres=False, mongo=False, checkpoint=False, knowledge=False)
    try:
        w = service(request)

        def pg():
            with w.factory() as session:
                session.scalar(text("SELECT 1"))

        def knowledge():
            if not hasattr(w.search, "index"):
                w.search.load()
            if not w.search.index.ntotal:
                raise ValueError

        for k, check in (
            ("postgres", pg),
            ("mongo", lambda: w.db.command("ping")),
            (
                "checkpoint",
                lambda: w.graph.checkpointer.get_tuple(
                    {"configurable": {"thread_id": "readiness"}}
                ),
            ),
            ("knowledge", knowledge),
        ):
            try:
                check()
                checks[k] = True
            except Exception:
                checks[k] = False
    except Exception:
        pass
    configured = bool(s.gemini_model and s.gemini_api_key)
    ready = all(checks.values()) and (s.api_provider == "fixture" or configured)
    if not ready:
        response.status_code = 503
    return dto.Ready(
        ready=ready,
        checks=checks,
        provider=s.api_provider,
        gemini_configured=configured,
        tracing_enabled=s.langsmith_tracing,
        tracing_configured=bool(s.langsmith_api_key),
    )


def present(w, r):
    if r.status == "rejected":
        raise HTTPException(409, "rejected")
    return dto.Result(
        **r.model_dump(),
        stage=r.history[-1] if r.history else "start",
        next_action=r.pending["kind"]
        if r.pending
        else ("retry" if r.status == "recoverable" else "end"),
        provider="gemini" if w.generation else "offline_fixture",
    )


@flow.post("")
def start(body: dto.New, request: Request) -> dto.Result:
    """Omit scripts for interactive input. Reuse the same UUID and body for replay."""
    w = service(request)
    visit(body.visit_id, request)
    return present(w, w.start_workflow(Start(**body.model_dump())))


@flow.get("/{run_id}")
def status(run_id: UUID, request: Request) -> dto.Result:
    w = service(request)
    return present(w, w.get_workflow_status(run_id))


@flow.get("/{run_id}/result")
def result(run_id: UUID, request: Request) -> dto.Result:
    """Pending runs return 409 until completed."""
    w = service(request)
    return present(w, w.get_workflow_result(run_id))


@flow.post("/{run_id}/input")
def customer(run_id: UUID, body: dto.Customer | dto.Approval, request: Request) -> dto.Result:
    """Supply the current interrupt token. Explicit null represents IVR silence."""
    w = service(request)
    if isinstance(body, dto.Approval):
        return present(
            w, w.approve(run_id, body.token, body.case_id, body.action, body.slot, body.reply)
        )
    return present(w, w.resume_customer_input(run_id, body.token, body.reply))


@flow.post("/{run_id}/resolve", dependencies=[Depends(operator)])
def resolve(run_id: UUID, body: dto.Review, request: Request) -> dto.Result:
    """Record a linked operator disposition. Cannot clear urgent safety restrictions."""
    w = service(request)
    return present(w, w.resume_human_review(run_id, **body.model_dump()))


@flow.post("/{run_id}/retry", dependencies=[Depends(operator)])
def retry(run_id: UUID, request: Request) -> dto.Result:
    w = service(request)
    return present(w, w.retry(run_id))


@catalog.get("/visits")
def visits(request: Request) -> list[dto.Visit]:
    w = service(request)
    with w.factory() as s:
        return [
            dto.Visit(
                visit_id=v.id,
                customer_id=v.customer_id,
                day=v.visit_date,
                appliance=v.appliance,
                status=v.status,
                priority=v.priority,
                suppressed=c.do_not_call,
            )
            for v, c in repo.visits(s, w.clock.tomorrow())
        ]


@catalog.get("/visits/{visit_id}")
def visit(visit_id: dto.Ref, request: Request) -> dto.Visit:
    for v in visits(request):
        if v.visit_id == visit_id:
            return v
    raise HTTPException(404, "unknown_visit")


@catalog.get("/technicians")
def technicians(request: Request) -> list[dto.Technician]:
    with service(request).factory() as s:
        return [dto.Technician(id=t.id, name=t.name) for t in repo.technicians(s)]


@catalog.get("/waiting-list")
def waiting(request: Request, include_allocated: bool = False) -> list[dto.Waiting]:
    w = service(request)
    with w.factory() as s:
        statuses = ["waiting", "allocated"] if include_allocated else ["waiting"]
        query = (
            select(Waiting, Approval.slot_id)
            .outerjoin(Approval)
            .where(Waiting.eligible_date == w.clock.tomorrow(), Waiting.status.in_(statuses))
            .order_by(Waiting.position, Approval.slot_id)
        )
        rows = {}
        for x, slot in s.execute(query):
            row = rows.setdefault(
                x.customer_id,
                dto.Waiting(
                    customer_id=x.customer_id,
                    position=x.position,
                    appliance=x.appliance,
                    status=x.status,
                    windows=[],
                ),
            )
            if slot is not None:
                row.windows.append(slot)
        return list(rows.values())


@ops.get("/workflows/{run_id}/conversation")
def conversation(run_id: UUID, request: Request) -> dto.Conversation:
    """Fictional dialogue and selected fields only. Never export a raw checkpoint."""
    w = service(request)
    w.get_workflow_status(run_id)
    query = {"workflow_run_id": str(run_id)}
    rows = w.db.call_transcripts.find(query).sort("attempt_number", 1)
    detail = w.db.extracted_details.find_one(query, sort=[("extracted.turn", -1)]) or {}
    state = detail.get("extracted", {})
    fields = dict(state.get("collected", {}))
    if state:
        fields.update(
            language=(state.get("observed") or {}).get("language"),
            urgency=state.get("urgency"),
            intent=state.get("effective_intent"),
        )
    return dto.Conversation(
        messages=[m for row in rows for m in row["messages"]], fields=fields
    )


@catalog.get("/schedule")
def schedule(request: Request) -> dto.Schedule:
    return dto.Schedule(**current(service(request)))


@catalog.post("/knowledge/ask")
def knowledge(body: dto.Question, request: Request) -> dto.Answer:
    w = service(request)
    a = ask(w.search, body.question, context=body.context, gemini=w.generation)
    if a.status == "technical_failure":
        raise HTTPException(503, "knowledge_unavailable")
    return dto.Answer(
        question=a.question,
        answer=a.answer,
        status=a.status,
        supported=a.answer_supported,
        human_review=a.requires_human_review,
        reason=a.reason,
        provider=a.provider,
        sources=a.supporting_document_ids,
        hits=[dto.Evidence(id=h.document.document_id, score=h.score) for h in a.hits],
    )


def report(batch):
    counts = dict(completed=0, customer=0, human=0, failed=0)
    for r in batch.workflows.values():
        kind = r["status"]
        if kind == "pending":
            kind = "human" if r["pending"]["kind"] == "human" else "customer"
        counts[kind if kind in counts else "failed"] += 1
    return dto.BatchReport(
        status="failed"
        if counts["failed"]
        else ("pending" if counts["human"] or counts["customer"] else "completed"),
        job=batch.job,
        day=batch.current["day"],
        total=len(batch.workflows),
        counts=counts,
        workflows={k: v["run"] for k, v in batch.workflows.items()},
        metrics=batch.current["metrics"],
    )


@ops.post("/batches")
def batch(body: dto.Job, request: Request) -> dto.BatchReport:
    """Run the approved ten-visit script synchronously, then reconcile releases."""
    return report(run_batch(service(request), body.operation_id, scripts()))


@ops.get("/batches/{batch_id}")
def summary(batch_id: UUID, request: Request) -> dto.BatchReport:
    return report(get_batch_summary(service(request), batch_id))


@ops.post("/schedule/reconcile")
def reconcile(body: dto.Job, request: Request) -> dto.Reconciliation:
    data = reconcile_schedule(service(request), body.operation_id)
    return dto.Reconciliation(**data, allocations=[r["customer_id"] for r in data["decisions"]])


def public_case(row):
    return dto.Case(case_id=row["_id"], **row)


@ops.get("/reviews")
def reviews(
    request: Request,
    status: Literal["pending", "resolved"] | None = None,
    priority: Literal["normal", "urgent"] | None = None,
    category: dto.Ref | None = None,
    visit: dto.Ref | None = None,
) -> list[dto.Case]:
    filters = dict(
        resolution_status=status, priority=priority, category=category, visit_id=visit
    )
    return [
        public_case(r)
        for r in service(request)
        .db.handoff_events.find({k: v for k, v in filters.items() if v})
        .limit(100)
    ]


@ops.get("/reviews/{case_id}")
def review(case_id: UUID, request: Request) -> dto.Case:
    row = service(request).db.handoff_events.find_one({"_id": str(case_id)})
    if not row:
        raise HTTPException(404, "unknown_case")
    return public_case(row)


@ops.get("/trace/{run_id}")
def trace(run_id: UUID, request: Request) -> dto.Trace:
    """Local execution evidence. A submitted ID alone does not prove remote ingestion."""
    return dto.Trace(**local_trace(service(request), run_id))
