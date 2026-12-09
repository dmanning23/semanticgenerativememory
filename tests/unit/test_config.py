import pytest
from pydantic import ValidationError

from sgmem.config import Settings


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in (
        "SGMEM_HOST",
        "SGMEM_PORT",
        "SGMEM_LOG_LEVEL",
        "SGMEM_DATABASE_URL",
        "SGMEM_HEALTHZ_DB_TIMEOUT_S",
    ):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.host == "127.0.0.1"
    assert s.port == 8000
    assert s.log_level == "INFO"
    assert s.healthz_db_timeout_s == 2.0
    assert s.database_url.startswith("postgresql+asyncpg://")


def test_env_prefix_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SGMEM_PORT", "9123")
    monkeypatch.setenv("SGMEM_HOST", "0.0.0.0")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.host, s.port) == ("0.0.0.0", 9123)


def test_invalid_port_names_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SGMEM_PORT", "abc")
    with pytest.raises(ValidationError, match="port"):
        Settings(_env_file=None)  # type: ignore[call-arg]
