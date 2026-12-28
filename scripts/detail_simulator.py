"""Explicit live or fixture-only IVR to detail simulation."""

import argparse
import json
from uuid import UUID, uuid4

from app.agents.calling import run_call
from app.agents.detail import run_turn
from app.core.clock import BusinessClock
from app.core.config import Settings
from app.schemas.calling import CallRequest
from app.schemas.detail import start
from app.services.extraction import Gemini
from app.services.fixture_extraction import FixtureProvider
from app.services.simulation import Scripted
from scripts.call_simulator import demo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--visit", required=True)
    parser.add_argument("--key", choices=["1", "3"], required=True)
    parser.add_argument("--provider", choices=["offline", "gemini"], required=True)
    parser.add_argument("--run-id", type=UUID, default=uuid4())
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--interactive", action="store_true")
    mode.add_argument("--replies", nargs="+")
    args = parser.parse_args()
    settings = Settings()
    clock = BusinessClock(settings.business_timezone)
    provider = Gemini(settings) if args.provider == "gemini" else FixtureProvider()
    print("Text simulation", args.run_id, provider.name)
    with demo(settings, clock.tomorrow()) as (factory, db):
        adapter = Scripted([args.key])
        call = run_call(
            CallRequest(workflow_run_id=args.run_id, visit_id=args.visit),
            adapter,
            factory=factory,
            db=db,
            settings=settings,
            clock=clock,
        )
        print(*adapter.history, sep="\n")
        if call.next_route != "detail_agent":
            print(call.model_dump_json())
            return
        state = start(call, clock.tomorrow())
        while state.next_route in ("detail_agent", "retry"):
            if state.error and (args.interactive or state.turn >= len(args.replies)):
                break
            print("Agent:", state.prompt)
            if args.interactive:
                reply = input("Customer: ")
            elif state.turn < len(args.replies):
                reply = args.replies[state.turn]
                print("Customer:", reply)
            else:
                print("Awaiting input. Replay with this ID and the extended reply list.")
                return
            if not reply.strip():
                print("No reply. Resume with the same ID.")
                return
            state = run_turn(
                call,
                state.turn + 1,
                reply,
                provider=provider,
                factory=factory,
                db=db,
                clock=clock,
            )
            print(json.dumps(state.model_dump(mode="json"), ensure_ascii=False, indent=2))
        if state.error:
            raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(
            f"Simulation stopped ({type(exc).__name__}). Check input and storage."
        ) from None
