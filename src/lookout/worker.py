"""`lookout-worker`: the scheduled worker loop.

A stub until PR 09 adds durable jobs. It connects as the application role, checks
the database once per `LOOKOUT_WORKER_POLL_SECONDS`, and exits cleanly on SIGINT,
SIGTERM or (on Windows) Ctrl+Break.
"""

import asyncio
import contextlib
import logging
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from lookout.db.engine import assert_rls_enforced, create_engine
from lookout.settings import Settings
from lookout.signals import install_shutdown_handlers
from lookout.telemetry import configure_tracing, start_span

log = logging.getLogger(__name__)

SERVICE_NAME = "lookout-worker"


async def _tick(engine: AsyncEngine) -> None:
    with start_span("worker.tick"):
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))


async def run_worker(
    settings: Settings,
    *,
    stop: asyncio.Event,
    started: asyncio.Event | None = None,
) -> None:
    """Run until `stop` is set. Raises before looping if the DB role is unsafe."""
    engine = create_engine(settings.require_database_url())
    try:
        await assert_rls_enforced(engine)
        log.info("lookout-worker started")
        if started is not None:
            started.set()
        while not stop.is_set():
            await _tick(engine)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_seconds)
    finally:
        await engine.dispose()
    log.info("lookout-worker stopped")


async def _main(settings: Settings) -> None:
    stop = asyncio.Event()
    install_shutdown_handlers(stop)
    await run_worker(settings, stop=stop)


def main() -> int:
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    provider = configure_tracing(settings, SERVICE_NAME)
    try:
        asyncio.run(_main(settings))
    finally:
        provider.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
