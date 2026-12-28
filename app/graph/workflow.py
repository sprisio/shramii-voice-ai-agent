"""One compiled customer graph. Dependencies live in closures, never in checkpoints."""

from operator import add
from typing import Annotated, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agents.calling import MENU, run_call, validate_target
from app.agents.decision import decide, resolve_case
from app.agents.detail import RecoveryRequired, run_turn
from app.rag.workflow import resolve
from app.repositories import relational as repo
from app.schemas.calling import CallRequest, CallResult
from app.schemas.decision import Request, Resolution
from app.schemas.detail import DetailResult
from app.services.observability import span
from app.services.simulation import Scripted, SimulationError


class State(TypedDict, total=False):
    run: str
    visit: str
    owner: str | None
    day: str
    fingerprint: str
    keys: list[str | None]
    replies: list[str]
    history: Annotated[list[str], add]
    answers: Annotated[list[dict], add]
    call: dict
    detail: dict
    rag: dict | None
    decision: dict
    resolution: dict
    applied: dict
    route: str
    error: str
    reply: str
    status: str


def route(state: State):
    return state["route"]


def output(value):
    return value.model_dump(mode="json")


def build(saver, *, factory, db, clock, settings, provider, search, generation=None):
    ctx = dict(factory=factory, db=db, clock=clock)
    graph = StateGraph(State)

    def node(name, *targets):
        def register(fn):
            def execute(state: State):
                if state["day"] != clock.tomorrow().isoformat():
                    return {"history": [name], "route": "failure", "error": "expired"}
                try:
                    with span(name):
                        patch = fn(state)
                except ValueError:
                    patch = {"route": "failure", "error": "invalid_or_stale"}
                return {"history": [name], **patch}

            graph.add_node(name, execute)
            graph.add_conditional_edges(name, route, [*targets, "failure"])
            return fn

        return register

    def call_request(s):
        return CallRequest(
            workflow_run_id=UUID(s["run"]), visit_id=s["visit"], customer_id=s["owner"]
        )

    @node("load_visit", "calling_agent")
    def load(s):
        with factory() as session:
            v = repo.visit(session, s["visit"])
            validate_target(
                call_request(s),
                v,
                repo.customer(session, v.customer_id) if v else None,
                clock.tomorrow(),
            )
        return dict(route="calling_agent")

    @node("calling_agent", "customer_input", "decision_agent")
    def calling(s):
        try:
            c = run_call(call_request(s), Scripted(s["keys"]), settings=settings, **ctx)
        except SimulationError:
            # Missing scripted input rolls back only the unanswered attempt.
            return dict(route="customer_input")
        return dict(
            call=output(c),
            route="customer_input" if c.next_route == "detail_agent" else "decision_agent",
        )

    def pause(s, kind, **fields):
        return interrupt(dict(kind=kind, run=s["run"], visit=s["visit"], **fields))

    @node("customer_input", "calling_agent", "detail_agent")
    def customer(s):
        if not s.get("call"):
            value = pause(s, "ivr", prompt=MENU)
            return dict(keys=[*s["keys"], value["reply"]], route="calling_agent")
        current = s["rag"]["state"] if s.get("rag") else s.get("detail")
        prompt = current["prompt"] if current else s["call"]["final_response"]
        remaining = s["replies"]
        reply = remaining[0] if remaining else pause(s, "customer", prompt=prompt)["reply"]
        return dict(reply=reply, replies=remaining[1:], route="detail_agent")

    def after(d):
        routes = {
            "detail_agent": "customer_input",
            "rag": "rag",
            "decision_agent": "decision_agent",
            "end": "decision_agent",
            "human_handoff": "decision_agent",
            "retry": "decision_agent",
        }
        if d.next_route not in routes:
            raise ValueError("Invalid detail route")
        return routes[d.next_route]

    @node("detail_agent", "customer_input", "rag", "decision_agent")
    def detail(s):
        number = s.get("detail", {}).get("turn", 0) + 1
        d = run_turn(
            CallResult.model_validate(s["call"]), number, s["reply"], provider=provider, **ctx
        )
        return dict(detail=output(d), rag=None, reply="", route=after(d))

    @node("rag", "customer_input", "decision_agent")
    def retrieval(s):
        turn = resolve(
            DetailResult.model_validate(s["detail"]), search=search, gemini=generation, **ctx
        )
        a = turn.result
        return dict(
            rag=output(turn),
            route=after(turn.state),
            answers=[
                dict(
                    answer=a.answer,
                    reason=a.reason,
                    sources=a.supporting_document_ids,
                    status=a.status,
                )
            ],
        )

    def checked(result):
        if result.processing_status != "complete":
            raise RecoveryRequired("Publication pending")
        return output(result)

    @node("decision_agent", "human_review", "alternative_approval", "finalize")
    def decision(s):
        result = decide(
            Request(call=s["call"], detail=s.get("detail"), rag=s.get("rag")), **ctx
        )
        target = "finalize"
        if result.review_required:
            target = "alternative_approval" if result.alternatives else "human_review"
        return dict(decision=checked(result), route=target)

    def review(s, kind):
        d = s["decision"]
        value = pause(
            s,
            kind,
            case_id=d["case_id"],
            priority=d["priority"],
            reason=d["reason"],
            category=d["reason_code"],
            options=d["alternatives"] if kind == "approval" else [],
        )
        return dict(resolution=value, route="apply_resolution")

    @node("human_review", "apply_resolution")
    def human(s):
        return review(s, "human")

    @node("alternative_approval", "apply_resolution")
    def alternative(s):
        return review(s, "approval")

    @node("apply_resolution", "human_review", "finalize")
    def apply(s):
        result = resolve_case(Resolution.model_validate(s["resolution"]), **ctx)
        return dict(
            applied=checked(result),
            route="human_review" if result.review_required else "finalize",
        )

    graph.add_node("failure", lambda s: dict(status="rejected", history=["failure"]))

    def finalize(s):
        with span("finalize"):
            return dict(status="completed", history=["finalize"])

    graph.add_node("finalize", finalize)
    graph.add_edge(START, "load_visit")
    for name in ("finalize", "failure"):
        graph.add_edge(name, END)
    return graph.compile(checkpointer=saver)
