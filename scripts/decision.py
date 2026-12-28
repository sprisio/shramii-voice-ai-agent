"""Fresh UUID-named local cohorts. Scripted IVR, fixture extraction, real stores."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from app.agents.calling import run_call
from app.agents.decision import decide, resolve_case
from app.agents.detail import run_turn
from app.core.clock import BusinessClock
from app.core.config import Settings
from app.rag.index import Search
from app.rag.workflow import resolve
from app.schemas.calling import CallRequest
from app.schemas.decision import Request, Resolution
from app.schemas.detail import Extraction
from app.services.batch import allocate, schedule
from app.services.fixture_extraction import AWAY, VAGUE, FixtureProvider
from app.services.review import pending
from app.services.simulation import Scripted
from scripts.call_simulator import demo


class Example(FixtureProvider):
    def extract(self, reply, state):
        if reply.startswith("It leaks near City Mall. Come "):
            return Extraction(
                intent="provide_details",
                language="en",
                urgency="normal",
                problem="leaks",
                landmark="City Mall",
                preferred_time_text=reply.split("Come ")[1],
            ), {}
        return super().extract(reply, state)


def window(hour):
    return f"It leaks near City Mall. Come {hour:02}:00-{hour + 2:02}:00"


CASES = {
    "A": ("V001", ["1"], [window(9)]),
    "B": ("V002", ["2"], []),
    "C": ("V003", ["3"], [window(16)]),
    "D": ("V007", ["3"], [window(9)]),
    "E": ("V008", ["1"], ["There is a burning smell from the appliance."]),
    "F": ("V009", ["1"], ["My AC is not cooling.", "How much will the repair cost?"]),
    "G": ("V005", ["1"], [AWAY, AWAY]),
    "H": ("V004", [None, None], []),
    "I": ("V010", ["1"], ["Do not call me again."]),
    "M1": ("V003", ["7", "7"], []),
    "M4": ("V006", ["1"], [VAGUE, VAGUE]),
    "second": ("V001", ["2"], []),
    "other": ("V002", ["3"], [window(16)]),
}
MANDATORY = ["M1", "H", "G", "M4", "D", "E", "F", "I"]


def upstream(local, ref, keys, replies, *, factory, db, clock, search=None):
    ctx = dict(factory=factory, db=db, clock=clock)
    call = run_call(CallRequest(visit_id=ref), Scripted(keys), settings=local, **ctx)
    detail = None
    for n, text in enumerate(replies, 1):
        detail = run_turn(call, n, text, provider=Example(), **ctx)
    rag = None
    if detail and detail.next_route == "rag":
        rag = resolve(detail, factory=factory, db=db, search=search or Search(), clock=clock)
    return Request(call=call, detail=detail, rag=rag)


def response(case_id, action):
    return Resolution(
        operation_id=uuid4(),
        case_id=case_id,
        operator="demo-reviewer",
        action=action,
        reason="Recorded simulated customer response",
        approved_slot=16 if action == "accept" else None,
        customer_reply="I accept 16:00-18:00" if action == "accept" else None,
    )


def scenario(label, local, clock):
    cohort = uuid4()
    with demo(local, clock.tomorrow(), isolated_id=cohort) as (factory, db):
        ctx = dict(factory=factory, db=db, clock=clock)
        evidence = dict(database=db.name, initial=schedule(**ctx), turns=[])
        names = {
            "integrated": ["D", "A", "C", "B", "E", "F", "G", "H", "I", "M4"],
            "initial": [],
            "J": ["B", "second"],
            "accept": ["D"],
            "decline": ["D"],
            "no_response": ["D"],
            "stale": ["D", "C", "other"],
        }.get(label, [label])
        requests = {name: upstream(local, *CASES[name], **ctx) for name in names}
        concurrent = {}
        if label == "J":
            with ThreadPoolExecutor(2) as pool:
                concurrent = {
                    name: pool.submit(decide, req, **ctx) for name, req in requests.items()
                }
        for name in names:
            ref, keys, replies = CASES[name]
            req = requests[name]
            result = concurrent[name].result(timeout=25) if concurrent else decide(req, **ctx)
            if name == "F" and result.reason_code != "pricing":
                raise RuntimeError("M7 requires the real local index")
            replay = decide(req, **ctx)
            if not replay.replayed or replay.processing_status != "complete":
                raise RuntimeError("Replay failed")
            evidence["turns"].append(
                dict(
                    scenario=name,
                    keys=keys,
                    replies=replies,
                    call=req.call.call_status,
                    detail=req.detail.status if req.detail else None,
                    decision=result.model_dump(mode="json"),
                    replay=replay.replayed,
                )
            )
            if name == "D":
                offer = result.case_id
        if label in {"accept", "decline", "no_response", "stale"}:
            cmd = response(offer, "accept" if label == "stale" else label)
            evidence["resolution"] = resolve_case(cmd, **ctx).model_dump(mode="json")
        if label in {"integrated", "J", "B", "C"}:
            job = uuid4()
            batch = allocate(job, **ctx)
            batch.pop("schedule")
            batch["replay"] = allocate(job, **ctx)["replayed"]
            evidence["batch"] = batch
        evidence["final"] = schedule(**ctx)
        evidence["pending"] = [
            {k: r[k] for k in ["_id", "category", "priority", "visit_id", "reason"]}
            for r in pending(db)
        ]
        evidence["logged"] = db.decision_logs.count_documents({})
        return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    labels = [
        "initial",
        "integrated",
        "J",
        "accept",
        "decline",
        "no_response",
        "stale",
        *list("ABCDEFGHI"),
        "M1",
        "M4",
    ]
    parser.add_argument("scenario", choices=[*labels, "all"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    local = Settings()
    clock = BusinessClock(local.business_timezone)
    selected = labels[1:] if args.scenario == "all" else [args.scenario]
    data = {k: scenario(k, local, clock) for k in selected}
    output = json.dumps(data, indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf8")
        print("Recorded", list(data))
    else:
        print(output)


if __name__ == "__main__":
    main()
