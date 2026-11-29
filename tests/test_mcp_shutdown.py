"""Shutdown with an MCP stream still open. Needs no database: the role check is stubbed
and nothing else touches Postgres before the first request to /readyz."""

import asyncio
import contextlib
import socket

import pytest
from mcp.client.client import Client
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from lookout import mcp_server
from lookout.settings import Settings
from tests.test_mcp_server import wait_healthy


@pytest.fixture
def skip_role_check(monkeypatch: pytest.MonkeyPatch) -> None:
    async def allowed(_engine: AsyncEngine) -> None:
        return None

    monkeypatch.setattr(mcp_server, "assert_rls_enforced", allowed)


@pytest.mark.usefixtures("skip_role_check")
async def test_open_listen_stream_does_not_block_shutdown() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    settings = Settings(
        database_url=SecretStr("postgresql://u:p@127.0.0.1:1/none"),
        mcp_port=port,
        mcp_shutdown_timeout_seconds=1,
    )
    stop = asyncio.Event()
    server = asyncio.create_task(mcp_server.serve(settings, stop=stop, sockets=[sock]))
    base_url = f"http://127.0.0.1:{port}"
    listening = asyncio.Event()

    async def hold_stream(client: Client) -> None:
        async with client.listen(tools_list_changed=True):
            listening.set()
            await asyncio.sleep(3600)

    try:
        await wait_healthy(base_url)
        async with Client(f"{base_url}/mcp") as client:
            holder = asyncio.create_task(hold_stream(client))
            await asyncio.wait_for(listening.wait(), 10)
            stop.set()
            # Without a graceful-shutdown limit uvicorn waits on the stream forever.
            await asyncio.wait_for(asyncio.shield(server), 8)
            holder.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await holder
    finally:
        stop.set()
        if not server.done():
            server.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await server
        sock.close()
