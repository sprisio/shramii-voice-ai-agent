"""Opt-in five-example verification using synthetic text and a shared request budget."""

import argparse
import json
import logging

from app.agents.calling import run_call
from app.agents.detail import run_turn
from app.core.clock import BusinessClock
from app.core.config import Settings
from app.schemas.calling import CallRequest
from app.services.extraction import Gemini
from app.services.fixture_extraction import AWAY, EN, HI, MIX, VAGUE
from app.services.simulation import Scripted
from scripts.call_simulator import demo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.parse_args()
    settings = Settings()
    settings.require_gemini()
    clock = BusinessClock(settings.business_timezone)
    gemini = Gemini(settings)
    with demo(settings, clock.tomorrow()) as (factory, db):
        for visit, key, reply in [
            ("V003", "1", EN),
            ("V002", "1", HI),
            ("V007", "3", MIX),
            ("V006", "1", VAGUE),
            ("V005", "1", AWAY),
        ]:
            if gemini.requests >= 5:
                break
            call = run_call(
                CallRequest(visit_id=visit),
                Scripted([key]),
                factory=factory,
                db=db,
                settings=settings,
                clock=clock,
            )
            result = run_turn(
                call, 1, reply, provider=gemini, factory=factory, db=db, clock=clock
            )
            print(
                json.dumps(
                    {"requests": gemini.requests, "result": result.model_dump(mode="json")},
                    ensure_ascii=False,
                ),
                flush=True,
            )
            if result.error:
                raise SystemExit(1)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        main()
    except Exception as exc:
        raise SystemExit(
            f"Verification stopped ({type(exc).__name__}). Check settings and services."
        ) from None
