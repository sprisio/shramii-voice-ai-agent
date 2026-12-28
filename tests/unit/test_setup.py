import subprocess
from pathlib import Path
from uuid import UUID

import pytest
from dotenv import dotenv_values

from app.core.config import Settings
from scripts import demo
from scripts.credentials import configure


def test_private_configuration_is_stable(monkeypatch, tmp_path, capsys):
    template = Path(__file__).parents[2] / ".env.example"
    (tmp_path / ".env.example").write_bytes(template.read_bytes())
    monkeypatch.setattr("scripts.credentials.available", lambda port: port)
    configure(tmp_path)
    before = (tmp_path / ".env").read_bytes()
    configure(tmp_path)
    assert before == (tmp_path / ".env").read_bytes()
    settings = Settings()
    assert settings.api_provider == "fixture" and not settings.langsmith_tracing
    assert settings.api_cohort and settings.compose_project_name.startswith("shramii_demo_")
    passwords = [
        settings.coord_pg_password,
        settings.coord_mongo_password,
        settings.operator_token,
    ]
    assert len({item.get_secret_value() for item in passwords}) == 3
    assert not capsys.readouterr().out


def test_preserve_existing_configuration(tmp_path):
    Path(".env").write_text("COORD_PG_PASSWORD=test-only\nOPERATOR_TOKEN=" + "x" * 28)
    configure(tmp_path)
    values = dotenv_values(".env")
    assert values["COORD_PG_PASSWORD"] == "test-only"
    assert values["OPERATOR_TOKEN"] == "x" * 28
    assert UUID(values["API_COHORT"])
    assert "COMPOSE_PROJECT_NAME" not in values


def test_unavailable_daemon(monkeypatch):
    def offline(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "docker")

    monkeypatch.setattr(subprocess, "run", offline)
    with pytest.raises(SystemExit, match="Docker Desktop"):
        demo.compose(Settings())


def test_busy_port(monkeypatch):
    def busy(port):
        raise OSError

    monkeypatch.setattr(demo, "check_port", busy)
    with pytest.raises(SystemExit, match="8000"):
        demo.require_port(8000)
