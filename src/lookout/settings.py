"""Runtime configuration, read from the environment.

Standard variable names are used where one exists (`DATABASE_URL`, `OTEL_*`).
Lookout-specific settings use the `LOOKOUT_` prefix.
"""

from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_POSTGRES_SCHEMES = ("postgresql://", "postgres://", "postgresql+asyncpg://")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LOOKOUT_", extra="ignore", validate_by_name=True)

    database_url: SecretStr | None = Field(default=None, validation_alias="DATABASE_URL")
    """Connection used by the MCP server and workers. Must be a non-owner role (see
    CONTRIBUTING.md), otherwise startup refuses to continue."""

    migrations_database_url: SecretStr | None = Field(
        default=None, validation_alias="MIGRATIONS_DATABASE_URL"
    )
    """Connection used by `lookout-migrate`. This role owns the schema."""

    db_app_role: str = "lookout_app"
    """Role that migrations grant table privileges to. It is the role in DATABASE_URL."""

    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8000, ge=0, le=65535)
    mcp_allowed_hosts: list[str] = Field(default_factory=list[str])
    """Host header values the MCP endpoint accepts when bound to a non-loopback address,
    e.g. `["lookout.example.com"]`. Empty disables the check (put a proxy in front)."""

    mcp_shutdown_timeout_seconds: int = Field(default=5, ge=0)
    """How long a stopping server waits for open MCP streams before closing them. Keep
    it under the supervisor's kill timeout (10 s for `docker stop`)."""

    worker_poll_seconds: float = Field(default=30.0, gt=0)

    db_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    db_command_timeout_seconds: float = Field(default=30.0, gt=0)

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    otel_traces_exporter: Literal["none", "console", "otlp"] = Field(
        default="none", validation_alias="OTEL_TRACES_EXPORTER"
    )
    """`otlp` sends spans to OTEL_EXPORTER_OTLP_ENDPOINT (OTLP over HTTP). Unlike the
    OpenTelemetry default, Lookout exports nothing unless asked."""

    otel_service_name: str | None = Field(default=None, validation_alias="OTEL_SERVICE_NAME")

    @field_validator("database_url", "migrations_database_url")
    @classmethod
    def _postgres_only(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(_POSTGRES_SCHEMES):
            raise ValueError("must be a postgresql:// URL")
        return value

    def require_database_url(self) -> str:
        if self.database_url is None:
            raise RuntimeError("DATABASE_URL is not set")
        return self.database_url.get_secret_value()

    def require_migrations_database_url(self) -> str:
        if self.migrations_database_url is None:
            raise RuntimeError("MIGRATIONS_DATABASE_URL is not set")
        return self.migrations_database_url.get_secret_value()
