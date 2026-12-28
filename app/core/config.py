"""Local configuration. Reading settings never connects to a provider."""

from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    Field,
    MongoDsn,
    PostgresDsn,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        hide_input_in_errors=True,
        str_strip_whitespace=True,
        str_min_length=1,
    )

    app_name: str = "shramii-ai"
    app_env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    business_timezone: str = "Asia/Kolkata"
    call_max_retries: int = Field(default=1, ge=0, le=1)

    postgres_url: SecretStr | None = None
    mongodb_url: SecretStr | None = None
    mongodb_database: str = "shramii"
    coord_pg_port: int = Field(default=56438, ge=1, le=65535)
    coord_mongo_port: int = Field(default=58018, ge=1, le=65535)
    coord_pg_password: SecretStr | None = None
    coord_mongo_password: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    langsmith_api_key: SecretStr | None = None
    langsmith_endpoint: Literal[
        "https://api.smith.langchain.com",
        "https://aws.api.smith.langchain.com",
        "https://eu.api.smith.langchain.com",
        "https://apac.api.smith.langchain.com",
    ] = "https://api.smith.langchain.com"
    langsmith_project: str = "shramii-ai"
    langsmith_tracing: bool = False
    operator_token: SecretStr | None = Field(default=None, min_length=24)
    api_cohort: UUID | None = None
    api_provider: Literal["fixture", "gemini"] = "fixture"
    # Shared dotenv keys consumed by Compose and the dashboard respectively.
    compose_project_name: str | None = None
    dashboard_api_url: str = "http://127.0.0.1:8000"
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    retrieval_top_k: int = Field(default=3, ge=1, le=20)

    @field_validator("business_timezone")
    @classmethod
    def check_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Unknown business timezone") from None
        return value

    @field_validator("gemini_api_key", "langsmith_api_key")
    @classmethod
    def check_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("Remove blank credentials or supply a valid key")
        return value

    @field_validator("postgres_url", "mongodb_url")
    @classmethod
    def check_url(cls, value: SecretStr | None, info: ValidationInfo) -> SecretStr | None:
        if value is None:
            return None
        dsn = PostgresDsn if info.field_name == "postgres_url" else MongoDsn
        try:
            parsed = dsn(value.get_secret_value())
        except ValidationError:
            raise ValueError("Invalid database URL") from None
        if dsn is PostgresDsn and parsed.scheme != "postgresql+psycopg":
            raise ValueError("Expected postgresql+psycopg driver")
        return value

    @model_validator(mode="after")
    def check_tracing(self) -> "Settings":
        if self.langsmith_tracing and not self.langsmith_api_key:
            raise ValueError("LANGSMITH_API_KEY is required when tracing is enabled")
        return self

    def require_gemini(self) -> tuple[str, SecretStr]:
        if not self.gemini_model or not self.gemini_api_key:
            raise ValueError("Set GEMINI_MODEL and GEMINI_API_KEY before using Gemini")
        return self.gemini_model, self.gemini_api_key
