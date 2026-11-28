import asyncio

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from lookout import worker
from lookout.db.engine import UnsafeDatabaseRoleError
from lookout.settings import Settings
from lookout.worker import run_worker
from tests._processes import read_until, spawn, stop_and_wait
from tests.conftest import PgDatabase

UNREACHABLE = SecretStr("postgresql://u:p@127.0.0.1:1/none")


@pytest.mark.postgres
async def test_worker_starts_ticks_and_stops(database: PgDatabase) -> None:
    settings = Settings(database_url=SecretStr(database.app_url), worker_poll_seconds=0.05)
    stop, started = asyncio.Event(), asyncio.Event()
    task = asyncio.create_task(run_worker(settings, stop=stop, started=started))
    await asyncio.wait_for(started.wait(), 10)
    await asyncio.sleep(0.2)  # several ticks
    assert not task.done()
    stop.set()
    await asyncio.wait_for(task, 5)


@pytest.mark.postgres
async def test_worker_refuses_the_owner_role(database: PgDatabase) -> None:
    settings = Settings(database_url=SecretStr(database.owner_url))
    with pytest.raises(UnsafeDatabaseRoleError):
        await run_worker(settings, stop=asyncio.Event())


@pytest.mark.postgres
async def test_entry_point_exits_cleanly_on_signal(database: PgDatabase) -> None:
    proc = await spawn("lookout-worker", {"DATABASE_URL": database.app_url})
    try:
        await read_until(proc, "lookout-worker started", seconds=15)
    finally:
        code, output = await stop_and_wait(proc)
    assert code == 0, output
    assert "lookout-worker stopped" in output


@pytest.fixture
def skip_role_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """For loop-behaviour tests that never reach a database."""

    async def allowed(_engine: AsyncEngine) -> None:
        return None

    monkeypatch.setattr(worker, "assert_rls_enforced", allowed)


@pytest.mark.usefixtures("skip_role_check")
async def test_worker_survives_database_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    recovered = asyncio.Event()

    async def flaky_tick(_engine: AsyncEngine) -> None:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise ConnectionRefusedError("database restarting")
        if calls >= 4:
            recovered.set()

    monkeypatch.setattr(worker, "_tick", flaky_tick)
    settings = Settings(database_url=UNREACHABLE, worker_poll_seconds=0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(run_worker(settings, stop=stop))
    await asyncio.wait_for(recovered.wait(), 5)  # two failures, then two good ticks
    assert not task.done()
    stop.set()
    await asyncio.wait_for(task, 5)


@pytest.mark.usefixtures("skip_role_check")
async def test_worker_stops_during_a_hung_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    entered = asyncio.Event()

    async def hung_tick(_engine: AsyncEngine) -> None:
        entered.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(worker, "_tick", hung_tick)
    stop = asyncio.Event()
    task = asyncio.create_task(run_worker(Settings(database_url=UNREACHABLE), stop=stop))
    await asyncio.wait_for(entered.wait(), 5)
    stop.set()
    await asyncio.wait_for(task, 1)
