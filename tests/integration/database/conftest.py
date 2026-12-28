"""Only newly created UUID-named test databases are removed during teardown."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.core.clock import BusinessClock
from app.core.config import Settings
from app.db.connections import mongo, postgres
from app.db.seed import seed
from app.repositories.documents import initialize

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def local():
    settings = Settings(_env_file=ROOT / ".env")
    if settings.postgres_url or settings.mongodb_url or settings.mongodb_database != "shramii":
        pytest.fail("Real database tests require the project Compose configuration")
    return settings


@pytest.fixture(scope="module")
def engine(local):
    yield from disposable(local)


@pytest.fixture
def fresh_engine(local):
    yield from disposable(local)


def disposable(local):
    name = "shramii_test_" + uuid4().hex
    admin = postgres(local)
    db = create_engine(
        admin.url.set(database=name),
        hide_parameters=True,
        connect_args={
            "connect_timeout": 5,
            "options": "-c lock_timeout=5000 -c statement_timeout=12000",
        },
    )
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
        try:
            with db.begin() as c:
                assert c.scalar(text("select current_database()")) == name
                assert not inspect(c).get_table_names()
                cfg = Config(str(ROOT / "alembic.ini"))
                cfg.attributes["connection"] = c
                command.upgrade(cfg, "head")
                command.upgrade(cfg, "head")
                command.check(cfg)
            yield db
        finally:
            db.dispose()
            conn.exec_driver_sql(f'DROP DATABASE "{name}"')
    admin.dispose()


@pytest.fixture
def day():
    return BusinessClock().tomorrow()


@pytest.fixture
def session(engine, day):
    with engine.connect() as conn:
        outer = conn.begin()
        try:
            with Session(conn, join_transaction_mode="create_savepoint") as s:
                seed(s, day)
                s.commit()
                yield s
        finally:
            outer.rollback()


@pytest.fixture
def documents(local):
    with mongo(local) as client:
        name = "shramii_test_" + uuid4().hex
        db = client[name]
        db.create_collection("call_transcripts")
        try:
            initialize(db)
            initialize(db)
            yield db
        finally:
            client.drop_database(name)
