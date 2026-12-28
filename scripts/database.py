"""Run from the checkout with python -m scripts.database COMMAND."""

import argparse
from pathlib import Path

from pymongo.errors import DuplicateKeyError
from sqlalchemy import func, select, text

from app.core.clock import BusinessClock
from app.core.config import Settings
from app.db.connections import mongo, postgres, sessions, verify
from app.db.models import Assignment, Customer, Slot, Technician, Visit, Waiting
from app.db.seed import seed
from app.repositories.documents import Handoff, human_cases, initialize, save
from app.repositories.relational import available, receipt

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=["check", "init-mongo", "seed", "counts", "schedule", "handoffs", "synthetic"],
    )
    cmd = parser.parse_args().command
    settings = Settings()
    if settings.postgres_url or settings.mongodb_url or settings.mongodb_database != "shramii":
        raise SystemExit("Demo tools require the local Compose defaults without URL overrides")
    day = BusinessClock(settings.business_timezone).tomorrow()
    if cmd in {"init-mongo", "handoffs", "synthetic", "check"}:
        with mongo(settings) as client:
            db = client[settings.mongodb_database]
            if cmd == "check":
                engine = postgres(settings)
                try:
                    verify(engine, client, db.name)
                finally:
                    engine.dispose()
            elif cmd == "init-mongo":
                initialize(db)
                print(sorted(db.list_collection_names()))
            elif cmd == "handoffs":
                print(human_cases(db))
            else:
                db = client["shramii_synthetic"]
                initialize(db)
                sample = Handoff.model_validate_json(
                    (ROOT / "data/samples/synthetic_handoff.json").read_bytes()
                )
                try:
                    save(db, sample)
                except DuplicateKeyError:
                    pass
                print("Synthetic only", human_cases(db))
        return
    engine = postgres(settings)
    try:
        with sessions(engine).begin() as s:
            if cmd == "seed":
                prior = receipt(s, "demo-cohort-v1")
                if prior and prior.payload["date"] != day.isoformat():
                    raise SystemExit(
                        f"Demo already seeded for {prior.payload['date']}. "
                        "Use an isolated new cohort. Existing history retained."
                    )
                print("Replay" if prior else "New", seed(s, day))
            elif cmd == "counts":
                for model in [Customer, Technician, Slot, Visit, Waiting, Assignment]:
                    print(
                        model.__tablename__, s.scalar(select(func.count()).select_from(model))
                    )
                print(day, "available", available(s, day))
            else:
                query = (ROOT / "scripts/tomorrow.sql").read_text(encoding="utf-8")
                for row in s.execute(text(query)):
                    print(*row)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
