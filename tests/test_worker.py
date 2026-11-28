import asyncio

import pytest
from pydantic import SecretStr

from lookout.db.engine import UnsafeDatabaseRoleError
from lookout.settings import Settings
from lookout.worker import run_worker
from tests._processes import read_until, spawn, stop_and_wait
from tests.conftest import PgDatabase

pytestmark = pytest.mark.postgres


async def test_worker_starts_ticks_and_stops(database: PgDatabase) -> None:
    settings = Settings(database_url=SecretStr(database.app_url), worker_poll_seconds=0.05)
    stop, started = asyncio.Event(), asyncio.Event()
    task = asyncio.create_task(run_worker(settings, stop=stop, started=started))
    await asyncio.wait_for(started.wait(), 10)
    await asyncio.sleep(0.2)  # several ticks
    assert not task.done()
    stop.set()
    await asyncio.wait_for(task, 5)


async def test_worker_refuses_the_owner_role(database: PgDatabase) -> None:
    settings = Settings(database_url=SecretStr(database.owner_url))
    with pytest.raises(UnsafeDatabaseRoleError):
        await run_worker(settings, stop=asyncio.Event())


async def test_entry_point_exits_cleanly_on_signal(database: PgDatabase) -> None:
    proc = await spawn("lookout-worker", {"DATABASE_URL": database.app_url})
    try:
        await read_until(proc, "lookout-worker started", seconds=15)
    finally:
        code, output = await stop_and_wait(proc)
    assert code == 0, output
    assert "lookout-worker stopped" in output
