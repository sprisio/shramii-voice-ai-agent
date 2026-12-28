"""Local fixture launcher. Run from the project root with python -m scripts.demo."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import dotenv_values, set_key
from requests import RequestException
from sqlalchemy import text

from app.core.clock import BusinessClock
from app.core.config import Settings
from app.repositories.documents import human_cases
from scripts.call_simulator import demo
from scripts.credentials import ROOT, check_port, configure


def require_port(port: int) -> None:
    try:
        check_port(port)
    except OSError:
        raise SystemExit(
            f"Port {port} is busy or reserved. Choose another free port."
        ) from None


def compose(settings: Settings) -> None:
    try:
        subprocess.run(["docker", "info"], capture_output=True, timeout=25, check=True)
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("Start Docker Desktop with Linux containers and retry.") from None
    cmd = ["docker", "compose"]
    running = subprocess.check_output(
        [*cmd, "ps", "--services", "--status", "running"], text=True
    ).splitlines()
    for service, port in [
        ("postgres", settings.coord_pg_port),
        ("mongo", settings.coord_mongo_port),
    ]:
        if service not in running:
            require_port(port)
    subprocess.run([*cmd, "up", "-d", "--wait", "postgres", "mongo"], check=True)


def inspect_cohort(settings: Settings, details: bool = False) -> None:
    day = BusinessClock(settings.business_timezone).tomorrow()
    with demo(settings, day, isolated_id=settings.api_cohort) as (factory, db), factory() as s:
        print("Visit date", day, "Database", db.name)
        for table in (
            "customers",
            "technicians",
            "schedule_slots",
            "visits",
            "waiting_list",
            "assignments",
        ):
            print(table, s.scalar(text(f"SELECT count(*) FROM {table}")))
        print("Migration", s.scalar(text("SELECT version_num FROM alembic_version")))
        print("MongoDB", sorted(db.list_collection_names()))
        if details:
            for row in s.execute(text((ROOT / "scripts/tomorrow.sql").read_text("utf8"))):
                print(*row)
            print("Human cases", human_cases(db))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup", "inspect", "fresh", "api", "ui"])
    parser.add_argument("--ui-port", type=int, default=8501)
    args = parser.parse_args()
    if ROOT != Path.cwd() or sys.prefix == sys.base_prefix:
        parser.error("Use the project virtual environment from its root directory.")
    if args.action == "setup" and not Path(".env").exists():
        configure()
    env = dotenv_values(".env")
    if not re.fullmatch(r"shramii_demo_[0-9a-f]{12}", env.get("COMPOSE_PROJECT_NAME") or ""):
        parser.error("Run setup in a clean copy. Existing custom .env requires manual startup.")
    for key in (
        "COMPOSE_PROJECT_NAME",
        "API_COHORT",
        "COORD_PG_PORT",
        "COORD_MONGO_PORT",
        "COORD_PG_PASSWORD",
        "COORD_MONGO_PASSWORD",
        "OPERATOR_TOKEN",
    ):
        if not env.get(key) or os.getenv(key, env[key]) != env[key]:
            parser.error(f"Missing or conflicting {key}. Check .env and shell overrides.")
    os.environ.update(API_PROVIDER="fixture", LANGSMITH_TRACING="false")
    cfg = Settings()
    if cfg.postgres_url or cfg.mongodb_url or cfg.business_timezone != "Asia/Kolkata":
        parser.error("Use local Compose connection settings and Asia/Kolkata.")
    print("Offline fixture | Simulated calls | Hosted tracing off", flush=True)
    if args.action == "fresh":
        set_key(".env", "API_COHORT", str(uuid4()), quote_mode="never")
        print("New cohort selected. Run setup and restart both servers. Old records retained.")
        return
    if args.action == "setup":
        compose(cfg)
        inspect_cohort(cfg)
        from app.rag.index import Search
        from app.rag.model import download

        try:
            download()
        except (RequestException, RuntimeError):
            raise SystemExit(
                "Model transfer or checksum failed. Check connectivity and rerun setup."
            ) from None
        search = Search()
        try:
            search.load()
        except (FileNotFoundError, ValueError, KeyError):
            search.build()
        print("FAISS entries", search.index.ntotal)
    elif args.action == "inspect":
        inspect_cohort(cfg, True)
    elif args.action == "api":
        url = urlsplit(cfg.dashboard_api_url)
        if url.hostname != "127.0.0.1" or url.scheme != "http" or not url.port:
            parser.error("Set DASHBOARD_API_URL to http://127.0.0.1:PORT")
        require_port(url.port)
        inspect_cohort(cfg)
        import uvicorn

        uvicorn.run("app.main:app", host="127.0.0.1", port=url.port, access_log=False)
    else:
        require_port(args.ui_port)
        from streamlit.web.cli import main as streamlit

        sys.argv = ["streamlit", "run", "frontend/app.py", "--server.port", str(args.ui_port)]
        streamlit()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError:
        raise SystemExit(
            "Check Docker Compose, image availability and selected ports."
        ) from None
    except ValueError as exc:
        if str(exc) == "Idempotency key reused for different input":
            raise SystemExit(
                "Old visit date. Stop servers and run scripts.demo fresh."
            ) from None
        raise SystemExit("Check .env, selected ports and the local knowledge index.") from None
