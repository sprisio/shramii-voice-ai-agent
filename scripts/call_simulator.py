"""Local text IVR with its own dated mock databases. No outbound transport."""

import argparse
import json
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from pymongo.errors import PyMongoError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.agents.calling import CallFailure, run_call
from app.core.clock import BusinessClock
from app.core.config import Settings
from app.core.logging import configure_logging
from app.db.connections import mongo, postgres, sessions
from app.db.seed import seed
from app.repositories import documents
from app.schemas.calling import CallRequest
from app.services.simulation import Scripted, SimulationError, Terminal

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def demo(settings: Settings, day: date, *, isolated_id: UUID | None = None):
    if settings.postgres_url or settings.mongodb_url or settings.mongodb_database != "shramii":
        raise ValueError("Use only the local Compose configuration for IVR demos")
    name = f"shramii_ivr_{day:%Y%m%d}"
    if isolated_id is not None:
        name = f"shramii_decision_{UUID(str(isolated_id)).hex}"
    admin = postgres(settings)
    engine = create_engine(
        admin.url.set(database=name),
        hide_parameters=True,
        connect_args={"connect_timeout": 5, "options": "-c lock_timeout=5000 -c timezone=UTC"},
    )
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if not conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": name}
            ):
                conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
        with engine.begin() as conn:
            cfg = Config(str(ROOT / "alembic.ini"))
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        factory = sessions(engine)
        with factory.begin() as s:
            seed(s, day)
        with mongo(settings) as client:
            db = client[name]
            documents.initialize(db)
            yield factory, db
    finally:
        engine.dispose()
        admin.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--visit", required=True)
    parser.add_argument("--run-id", type=UUID, default=uuid4())
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--interactive", action="store_true")
    mode.add_argument("--no-answer", action="store_true")
    mode.add_argument("--responses", nargs="+", help="Use :silence for an unanswered attempt")
    args = parser.parse_args()
    try:
        settings = Settings()
        configure_logging(settings.log_level)
        request = CallRequest(visit_id=args.visit, workflow_run_id=args.run_id)
        clock = BusinessClock(settings.business_timezone)
        print(f"Local simulation | Run {request.workflow_run_id}", flush=True)
        if args.interactive:
            adapter = Terminal()
        elif args.no_answer:
            adapter = Scripted([None] * (1 + settings.call_max_retries))
        else:
            adapter = Scripted([None if x == ":silence" else x for x in args.responses])
        with demo(settings, clock.tomorrow()) as (factory, db):
            try:
                result = run_call(
                    request, adapter, factory=factory, db=db, settings=settings, clock=clock
                )
            finally:
                if isinstance(adapter, Scripted):
                    for line in adapter.history:
                        print(line)
            print(json.dumps(result.model_dump(mode="json"), indent=2))
    except ValidationError:
        parser.error("Invalid settings or IVR contract")
    except (ValueError, SimulationError, CallFailure) as error:
        parser.error(str(error))
    except (SQLAlchemyError, PyMongoError):
        parser.error("Demo storage unavailable. Check the local Compose services.")


if __name__ == "__main__":
    main()
