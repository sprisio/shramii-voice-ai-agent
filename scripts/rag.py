"""Local multilingual retrieval and optional synthetic Gemini demonstration."""

import argparse
import json
import sys
from pathlib import Path

from app.agents.calling import run_call
from app.agents.detail import run_turn
from app.core.clock import BusinessClock
from app.core.config import Settings
from app.rag.answer import THRESHOLD, ask
from app.rag.evaluation import evaluate
from app.rag.index import Search
from app.rag.model import download
from app.rag.workflow import resolve
from app.schemas.calling import CallRequest
from app.services.extraction import Gemini
from app.services.fixture_extraction import FixtureProvider
from app.services.simulation import Scripted
from scripts.call_simulator import demo

COMBINED = "My AC is not cooling. How much does servicing cost?"
M7 = "How much will the repair cost?"
QUESTIONS = [
    "What is the AC servicing charge?",
    "वॉशिंग मशीन की जाँच का कितना शुल्क है?",
    "Fridge ki checking ka charge kya hai?",
    "How do I cancel my visit?",
]


def summary(answer):
    result = answer.model_dump(mode="json", exclude={"hits"})
    result["hits"] = [
        dict(id=h.document.document_id, score=h.score, source=h.document.source)
        for h in answer.hits
    ]
    return result


def integrated(search, settings, model):
    clock = BusinessClock(settings.business_timezone)
    rows = []
    with demo(settings, clock.tomorrow()) as (factory, db):
        for visit, reply in [("V001", COMBINED), ("V009", M7)]:
            ctx = dict(factory=factory, db=db, clock=clock)
            call = run_call(
                CallRequest(visit_id=visit), Scripted(["1"]), settings=settings, **ctx
            )
            # Fixed synthetic extraction keeps the live budget for grounded answers.
            state = run_turn(call, 1, reply, provider=FixtureProvider(), **ctx)
            args = dict(factory=factory, db=db, search=search, gemini=model)
            turn = resolve(state, **args)
            if resolve(state, **args) != turn:
                raise RuntimeError("Replay mismatch")
            run = str(call.workflow_run_id)
            rows.append(
                dict(
                    database=db.name,
                    run=run,
                    visit=visit,
                    reply=reply,
                    extraction=state.provider,
                    details=turn.state.collected.model_dump(mode="json"),
                    next_route=turn.state.next_route,
                    answer=summary(turn.result),
                    events=db.retrieval_events.count_documents({"workflow_run_id": run}),
                )
            )
    return rows


def execute(args):
    if args.action == "download":
        download()
        return {"download": "ready"}
    search = Search(top_k=args.top_k)
    if args.action == "build":
        search.build()
    elif args.action != "ask":
        search.load()
    if args.action in {"build", "inspect"}:
        return dict(
            index=type(search.index).__name__,
            count=search.index.ntotal,
            **search.manifest(search.rows),
        )
    if args.action == "evaluate":
        result = evaluate(search, THRESHOLD)
        if args.output:
            args.output.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
            )
        return result["metrics"]
    if args.action == "search":
        return dict(
            question=args.question,
            provider="local",
            hits=[hit.model_dump() for hit in search.search(args.question)],
        )
    settings = Settings()
    model = Gemini(settings) if args.live else None
    if args.action == "ask":
        return summary(ask(search, args.question, gemini=model))
    result = {}
    if args.action == "verify":
        result["questions"] = [summary(ask(search, q, gemini=model)) for q in QUESTIONS]
    result["demo"] = integrated(search, settings, model)
    result["requests"] = model.requests if model else 0
    if args.output:
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    return result


def main():
    sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices="download build inspect search ask evaluate demo verify".split()
    )
    parser.add_argument("--question")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action in {"search", "ask"} and not args.question:
        parser.error("Provide --question")
    try:
        print(json.dumps(execute(args), ensure_ascii=False, indent=2))
    except Exception as exc:
        parser.error(
            f"{args.action} failed ({type(exc).__name__}). Check model, index and services."
        )


if __name__ == "__main__":
    main()
