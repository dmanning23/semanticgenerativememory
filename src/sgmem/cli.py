"""Command line entry point: `sgmem api | worker | migrate`."""

import argparse
import asyncio
import logging
import signal

import uvicorn

from sgmem.app import create_app
from sgmem.config import Settings, get_settings
from sgmem.store.migrations import upgrade

logger = logging.getLogger(__name__)


def _migrate(settings: Settings) -> int:
    try:
        upgrade(settings.database_url)
    except Exception as exc:  # noqa: BLE001 - report type only; message may leak the URL
        logger.error("migration failed: %s", type(exc).__name__)
        return 1
    return 0


def _api(settings: Settings) -> int:
    if _migrate(settings) != 0:
        return 1
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )
    return 0


async def _wait_for_signal() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    logger.info("worker started (stub)")
    await stop.wait()
    logger.info("worker stopping")


def _worker(settings: Settings) -> int:
    asyncio.run(_wait_for_signal())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sgmem", description="SGMem memory proxy")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("api", help="run migrations, then serve the proxy and web UI")
    sub.add_parser("worker", help="run background jobs")
    sub.add_parser("migrate", help="apply database migrations")
    args = parser.parse_args(argv)

    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    handlers = {"api": _api, "worker": _worker, "migrate": _migrate}
    return handlers[args.command](settings)


if __name__ == "__main__":
    raise SystemExit(main())
