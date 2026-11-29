import pytest
from pydantic import ValidationError

from lookout.settings import Settings


def test_reads_standard_and_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:pw@db/lookout")
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "console")
    monkeypatch.setenv("LOOKOUT_MCP_PORT", "9001")
    monkeypatch.setenv("LOOKOUT_MCP_ALLOWED_HOSTS", '["lookout.example.com"]')
    settings = Settings()
    assert settings.require_database_url() == "postgresql://app:pw@db/lookout"
    assert settings.otel_traces_exporter == "console"
    assert settings.mcp_port == 9001
    assert settings.mcp_allowed_hosts == ["lookout.example.com"]


def test_secrets_stay_out_of_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:hunter2@db/lookout")
    assert "hunter2" not in repr(Settings())


def test_rejects_non_postgres_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql://app:pw@db/lookout")
    with pytest.raises(ValidationError, match="postgresql"):
        Settings()


def test_missing_database_url_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        Settings().require_database_url()
