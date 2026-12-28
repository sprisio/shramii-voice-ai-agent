"""Keep unit and HTTP tests independent of developer settings."""

import os

import pytest

from app.core.config import Settings


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch, tmp_path):
    from langsmith import tracing_context

    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
    with tracing_context(enabled=False):
        yield
