import signal
import subprocess
import sys
import time

import pytest

from sgmem.cli import main
from sgmem.config import get_settings


def test_migrate_calls_upgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr("sgmem.cli.upgrade", lambda url: calls.append(url))
    assert main(["migrate"]) == 0
    assert calls == [get_settings().database_url]


def test_api_migrates_then_serves(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    monkeypatch.setattr("sgmem.cli.upgrade", lambda url: order.append("upgrade"))
    monkeypatch.setattr("sgmem.cli.uvicorn.run", lambda *a, **k: order.append("uvicorn.run"))
    assert main(["api"]) == 0
    assert order == ["upgrade", "uvicorn.run"]


def test_migrate_unreachable_db_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("SGMEM_DATABASE_URL", "postgresql+asyncpg://u:s3cret@127.0.0.1:1/x")
    start = time.monotonic()
    assert main(["migrate"]) == 1
    assert time.monotonic() - start < 15
    assert "s3cret" not in caplog.text


def test_api_does_not_serve_when_migration_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[bool] = []

    def boom(url: str) -> None:
        raise RuntimeError("nope")

    monkeypatch.setattr("sgmem.cli.upgrade", boom)
    monkeypatch.setattr("sgmem.cli.uvicorn.run", lambda *a, **k: served.append(True))
    assert main(["api"]) == 1
    assert not served


def test_worker_exits_cleanly_on_sigterm() -> None:
    p = subprocess.Popen(
        [sys.executable, "-m", "sgmem.cli", "worker"], stderr=subprocess.PIPE, text=True
    )
    assert p.stderr is not None
    try:
        # Wait for the readiness line so the signal handler is installed (imports are slow).
        deadline = time.monotonic() + 20
        ready = False
        while time.monotonic() < deadline:
            if "worker started" in p.stderr.readline():
                ready = True
                break
        assert ready
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()
        p.stderr.close()


def test_no_subcommand_exits_nonzero() -> None:
    with pytest.raises(SystemExit) as e:
        main([])
    assert e.value.code != 0
