from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_defaults():
    settings = Settings()
    assert settings.app_name == "shramii-ai"
    assert settings.business_timezone == "Asia/Kolkata"
    assert settings.log_level == "INFO"
    assert not settings.debug and not settings.langsmith_tracing
    assert settings.postgres_url is settings.mongodb_url is None
    assert settings.gemini_api_key is settings.langsmith_api_key is None


def test_example_is_usable():
    assert Settings(_env_file=ROOT / ".env.example") == Settings()


def test_environment_overrides_dotenv(monkeypatch):
    Path(".env").write_text("LOG_LEVEL=ERROR\nAPP_ENV=test\n", encoding="utf-8")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("RETRIEVAL_TOP_K", "5")
    settings = Settings()
    assert (settings.app_env, settings.log_level, settings.retrieval_top_k) == (
        "test",
        "DEBUG",
        5,
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("app_env", "unknown"),
        ("business_timezone", "Missing/Zone"),
        ("log_level", "LOUD"),
        ("retrieval_top_k", 0),
        ("retrieval_top_k", 21),
        ("langsmith_tracing", True),
        ("langsmith_api_key", "   "),
        ("gemini_api_key", "   "),
        ("postgres_url", "postgresql+asyncpg://demo:private@localhost/demo"),
        ("postgres_url", "http://private.example"),
        ("mongodb_url", "invalid-private"),
    ],
)
def test_invalid(field, value):
    with pytest.raises(ValidationError) as error:
        Settings(**{field: value})
    assert "private" not in str(error.value)


def test_secrets():
    settings = Settings(
        postgres_url="postgresql+psycopg://demo:private@localhost/demo",
        mongodb_url="mongodb://demo:private@localhost/demo",
        gemini_api_key="private",
        gemini_model="demo",
        langsmith_api_key="private",
        langsmith_tracing=True,
    )
    assert "private" not in repr(settings) + str(settings) + settings.model_dump_json()
    assert settings.require_gemini()[0] == "demo"


def test_missing_model_credentials():
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        Settings().require_gemini()
