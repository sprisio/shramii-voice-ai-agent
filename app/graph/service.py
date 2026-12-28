"""Serialized per-thread execution and safe public summaries."""

import hashlib
from contextlib import contextmanager
from uuid import UUID, uuid5

from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.graph.workflow import build, output
from app.schemas.calling import CallRequest
from app.schemas.decision import Resolution
from app.services.review import case


class Start(CallRequest):
    keys: list[str | None] = Field(default_factory=list, max_length=2)
    replies: list[str] = Field(default_factory=list, max_length=8)


class Summary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: UUID
    thread: str
    visit: str
    status: str
    history: list[str]
    checkpoint: str | None = None
    pending: dict | None = None
    decision: dict | None = None
    answers: list[dict] = Field(default_factory=list)
    error: str | None = None


class WorkflowError(RuntimeError):
    """Public errors contain a category only."""


class Workflow:
    def __init__(self, saver, *, factory, db, clock, limit=48, observer=None, **deps):
        self.observer = observer
        self.search = deps["search"]
        self.generation = deps.get("generation")
        self.factory, self.db, self.clock = factory, db, clock
        self.graph = build(saver, factory=factory, db=db, clock=clock, **deps)
        self.limit = limit

    @contextmanager
    def locked(self, run):
        thread = "visit:" + str(UUID(str(run)))
        config = {"configurable": {"thread_id": thread}, "recursion_limit": self.limit}
        try:
            with tracing_context(enabled=False), self.factory.begin() as s:
                s.scalar(select(func.pg_advisory_xact_lock(func.hashtextextended(thread, 0))))
                yield config, self.graph.get_state(config)
        except WorkflowError:
            raise
        except GraphRecursionError:
            raise WorkflowError("execution_limit") from None
        except Exception:
            raise WorkflowError("storage_or_execution_failure") from None

    def summary(self, snap):
        s = snap.values
        if not s:
            raise WorkflowError("unknown_thread")
        config = snap.config["configurable"]
        pending = None
        if snap.interrupts:
            item = snap.interrupts[0]
            pending = dict(**item.value, token=item.id)
        status = "pending" if pending else s.get("status", "recoverable")
        decision = s.get("applied") or s.get("decision")
        if decision:
            decision = {k: v for k, v in decision.items() if k != "context"}
            decision["case_id"] = s["decision"]["case_id"]
        return Summary(
            run=s["run"],
            thread=config["thread_id"],
            visit=s["visit"],
            status=status,
            history=s.get("history", []) + list(snap.next if pending else []),
            checkpoint=config.get("checkpoint_id"),
            pending=pending,
            decision=decision,
            answers=s.get("answers", []),
            error=s.get("error"),
        )

    def invoke(self, config, value):
        if self.observer:
            run = config["configurable"]["thread_id"].split(":")[1]
            start = isinstance(value, dict)
            visit = value["visit"] if start else self.graph.get_state(config).values["visit"]
            with self.observer.operation(
                run, "workflow" if start else "continuation", visit
            ) as root:
                result = self._execute(config, value)
                root["status"] = result.status
                return result
        return self._execute(config, value)

    def _execute(self, config, value):
        self.graph.invoke(value, config, durability="sync")
        return self.summary(self.graph.get_state(config))

    def start_workflow(self, req: Start) -> Summary:
        with self.locked(req.workflow_run_id) as (cfg, snap):
            fingerprint = hashlib.sha256(req.model_dump_json().encode()).hexdigest()
            if snap.values:
                if snap.values.get("fingerprint") != fingerprint:
                    raise WorkflowError("conflicting_start")
                return self.summary(snap)
            return self.invoke(
                cfg,
                dict(
                    run=str(req.workflow_run_id),
                    visit=req.visit_id,
                    owner=req.customer_id,
                    keys=req.keys,
                    replies=req.replies,
                    fingerprint=fingerprint,
                    day=self.clock.tomorrow().isoformat(),
                ),
            )

    def get_workflow_status(self, run) -> Summary:
        with self.locked(run) as (_, snap):
            return self.summary(snap)

    def get_workflow_result(self, run) -> Summary:
        result = self.get_workflow_status(run)
        if result.status not in {"completed", "rejected"}:
            raise WorkflowError("unfinished")
        return result

    def retry(self, run) -> Summary:
        with self.locked(run) as (cfg, snap):
            if self.summary(snap).status != "recoverable":
                raise WorkflowError("not_retryable")
            return self.invoke(cfg, None)

    def resume_customer_input(self, run, token, reply) -> Summary:
        return self.resume(run, token, "customer", reply)

    def resume_human_review(self, run, token, case_id, operator, reason) -> Summary:
        return self.resume(run, token, "human", (case_id, operator, reason))

    def approve(self, run, token, case_id, action, slot=None, reply=None) -> Summary:
        return self.resume(run, token, "approval", (case_id, action, slot, reply))

    def resume(self, run, token, kind, data):
        with self.locked(run) as (cfg, snap):
            view = self.summary(snap)
            p = view.pending
            if not p or p["token"] != token or p["run"] != str(run) or p["visit"] != view.visit:
                raise WorkflowError("stale_interrupt")
            if snap.values["day"] != self.clock.tomorrow().isoformat():
                raise WorkflowError("expired")
            if kind == "customer" and p["kind"] in {"ivr", "customer"}:
                if not (data is None and p["kind"] == "ivr") and (
                    not isinstance(data, str) or not data.strip()
                ):
                    raise WorkflowError("invalid_reply")
                value = {"reply": data}
            elif kind in {"human", "approval"} and p["kind"] == kind:
                row = case(self.db, p["case_id"])
                if (
                    str(data[0]) != p["case_id"]
                    or not row
                    or row["workflow_run_id"] != str(run)
                    or row["visit_id"] != view.visit
                    or row["resolution_status"] != "pending"
                    or row["customer_id"] != view.decision["customer_id"]
                ):
                    raise WorkflowError("invalid_case")
                if p["priority"] == "urgent":
                    raise WorkflowError("safety_clearance_required")
                if kind == "human":
                    params = dict(action="reviewed", operator=data[1], reason=data[2])
                else:
                    _, action, slot, reply = data
                    if action not in {"decline", "no_response", "accept"} or (
                        action == "accept"
                        and (
                            slot not in p["options"]
                            or reply != f"I accept {slot:02}:00-{slot + 2:02}:00"
                        )
                    ):
                        raise WorkflowError("invalid_approval")
                    params = dict(
                        action=action,
                        approved_slot=slot,
                        customer_reply=reply,
                        operator="simulated-customer",
                        reason="Recorded alternative response",
                    )
                try:
                    value = output(
                        Resolution(
                            operation_id=uuid5(view.run, token), case_id=p["case_id"], **params
                        )
                    )
                except ValueError:
                    raise WorkflowError("invalid_resolution") from None
            else:
                raise WorkflowError("wrong_interrupt_type")
            return self.invoke(cfg, Command(resume=value))
