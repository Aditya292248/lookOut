import asyncio
import socket
from collections.abc import AsyncGenerator

import httpx
import pytest
from mcp.client.client import Client
from pydantic import SecretStr

from lookout.mcp_server import serve
from lookout.settings import Settings
from tests._processes import spawn, stop_and_wait
from tests.conftest import PgDatabase

pytestmark = pytest.mark.postgres


def bound_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    return sock


async def wait_healthy(base_url: str, seconds: float = 15) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    async with httpx.AsyncClient() as http:
        while True:
            try:
                if (await http.get(f"{base_url}/healthz")).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            if loop.time() > deadline:
                raise TimeoutError(f"{base_url} did not become healthy")
            await asyncio.sleep(0.1)


async def assert_answers_mcp(base_url: str) -> None:
    """Connect, check who answered, and make one request. (`ping` was removed in
    protocol revision 2026-07-28, so `tools/list` is the round trip.)"""
    async with Client(f"{base_url}/mcp") as client:
        assert client.server_info is not None
        assert client.server_info.name == "lookout"
        assert (await client.list_tools()).tools == []


@pytest.fixture
async def server_url(database: PgDatabase) -> AsyncGenerator[str]:
    sock = bound_socket()
    port = sock.getsockname()[1]
    url = SecretStr(database.app_url)
    settings = Settings(database_url=url, mcp_host="127.0.0.1", mcp_port=port)
    stop = asyncio.Event()
    task = asyncio.create_task(serve(settings, stop=stop, sockets=[sock]))
    base_url = f"http://127.0.0.1:{port}"
    try:
        await wait_healthy(base_url)
        yield base_url
    finally:
        stop.set()
        await asyncio.wait_for(task, 15)  # shuts down without raising
        sock.close()


async def test_health_and_readiness(server_url: str) -> None:
    async with httpx.AsyncClient() as http:
        assert (await http.get(f"{server_url}/healthz")).json() == {"status": "ok"}
        assert (await http.get(f"{server_url}/readyz")).json() == {"status": "ok"}


async def test_answers_over_streamable_http(server_url: str) -> None:
    await assert_answers_mcp(server_url)


async def test_refuses_to_start_as_the_owner_role(database: PgDatabase) -> None:
    sock = bound_socket()
    settings = Settings(database_url=SecretStr(database.owner_url), mcp_port=sock.getsockname()[1])
    try:
        with pytest.raises(RuntimeError, match="failed to start"):
            await asyncio.wait_for(serve(settings, stop=asyncio.Event(), sockets=[sock]), 15)
    finally:
        sock.close()


async def test_entry_point_starts_answers_and_stops(database: PgDatabase) -> None:
    with bound_socket() as sock:
        port = sock.getsockname()[1]
    proc = await spawn(
        "lookout-mcp",
        {"DATABASE_URL": database.app_url, "LOOKOUT_MCP_PORT": str(port)},
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        await wait_healthy(base_url)
        await assert_answers_mcp(base_url)
    finally:
        code, output = await stop_and_wait(proc)
    assert code == 0, output
    assert "lookout-mcp stopped" in output
