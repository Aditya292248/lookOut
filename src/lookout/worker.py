"""`lookout-worker`: the scheduled worker loop.

A stub until PR 09 adds durable jobs. It connects as the application role, checks
the database once per `LOOKOUT_WORKER_POLL_SECONDS`, and exits cleanly on SIGINT,
SIGTERM or (on Windows) Ctrl+Break, even in the middle of a tick.

Startup problems (no database, an unsafe role) are fatal. Database errors after
startup are logged and retried on the next tick, so a Postgres restart does not
take the worker down.
"""

import asyncio
import contextlib
import logging
import sys

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from lookout.db.engine import UnsafeDatabaseRoleError, assert_rls_enforced, create_engine
from lookout.settings import Settings
from lookout.signals import install_shutdown_handlers
from lookout.telemetry import configure_tracing, start_span

log = logging.getLogger(__name__)

SERVICE_NAME = "lookout-worker"


async def _tick(engine: AsyncEngine) -> None:
    with start_span("worker.tick"):
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))


# What a lost or restarting database looks like from asyncpg and SQLAlchemy.
TRANSIENT_DB_ERRORS = (DBAPIError, OSError, TimeoutError)


async def _tick_until_stopped(engine: AsyncEngine, stop: asyncio.Event) -> bool:
    """Run one tick, abandoning it if `stop` is set first. Returns False if stopped."""
    tick = asyncio.ensure_future(_tick(engine))
    stopped = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({tick, stopped}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopped.cancel()
    if not tick.done():
        tick.cancel()
        with contextlib.suppress(asyncio.CancelledError, *TRANSIENT_DB_ERRORS):
            await tick
        return False
    try:
        tick.result()
    except TRANSIENT_DB_ERRORS:
        log.warning("worker tick failed; retrying next interval", exc_info=True)
    return True


async def run_worker(
    settings: Settings,
    *,
    stop: asyncio.Event,
    started: asyncio.Event | None = None,
) -> None:
    """Run until `stop` is set. Raises before looping if the DB role is unsafe."""
    engine = create_engine(
        settings.require_database_url(),
        connect_timeout=settings.db_connect_timeout_seconds,
        command_timeout=settings.db_command_timeout_seconds,
    )
    try:
        await assert_rls_enforced(engine)
        log.info("lookout-worker started")
        if started is not None:
            started.set()
        while not stop.is_set():
            if not await _tick_until_stopped(engine, stop):
                break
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
    except (UnsafeDatabaseRoleError, *TRANSIENT_DB_ERRORS):
        log.exception("lookout-worker failed to start")
        return 1
    finally:
        provider.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
