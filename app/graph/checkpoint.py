"""Use the same isolated database and a separate schema."""

from contextlib import contextmanager

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row


@contextmanager
def checkpoints(engine):
    url = engine.url
    with psycopg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=url.database,
        connect_timeout=5,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options="-c lock_timeout=5000 -c statement_timeout=20000",
    ) as conn:
        conn.execute("SELECT pg_advisory_lock(8008)")
        try:
            conn.execute("CREATE SCHEMA IF NOT EXISTS workflow_checkpoints")
            conn.execute("SET search_path TO workflow_checkpoints")
            saver = PostgresSaver(conn)
            saver.setup()
        finally:
            conn.execute("SELECT pg_advisory_unlock(8008)")
        yield saver
