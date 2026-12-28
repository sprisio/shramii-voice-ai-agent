import logging
from io import StringIO

import pytest

from app.core.logging import configure_logging


@pytest.fixture
def logger(monkeypatch):
    # Keep pytest's capture handlers out of the application logger.
    target = logging.Logger("shramii")
    original = logging.getLogger
    monkeypatch.setattr(
        logging, "getLogger", lambda name=None: target if name == "shramii" else original(name)
    )
    logger = configure_logging("INFO")
    output = StringIO()
    logger.handlers[0].setStream(output)
    return logger, output


def test_repeat_configuration(logger):
    logger, stream = logger
    assert configure_logging("WARNING") is logger
    assert len(logger.handlers) == 1
    assert not logger.propagate
    logger.info("suppressed")
    logger.warning("started", extra={"run_id": "abc"})
    output = stream.getvalue()
    assert output[:4].isdigit()
    assert "suppressed" not in output
    assert output.count("WARNING shramii run=abc started") == 1


def test_redaction(logger):
    logger, stream = logger
    logger.info("postgresql+psycopg://user:private@localhost/db")
    logger.info("mongodb://user:private@localhost/db")
    logger.info("GEMINI_API_KEY=%s", "private")
    logger.info("Authorization: Bearer private")
    output = stream.getvalue()
    assert "private" not in output and "localhost" not in output
    assert "run=-" in output
