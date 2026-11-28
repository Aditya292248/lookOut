"""`lookout-mcp`: the public MCP server over Streamable HTTP.

No tools are registered yet (PR 08 adds them). The server answers the MCP
handshake and `ping` at `/mcp`, and exposes:

- `GET /healthz`: the process is up.
- `GET /readyz`: the database answers.
"""

import asyncio
import logging
import socket
import sys
from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import asynccontextmanager, contextmanager

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from lookout import __version__
from lookout.db.engine import assert_rls_enforced, create_engine
from lookout.settings import Settings
from lookout.signals import install_shutdown_handlers
from lookout.telemetry import configure_tracing

log = logging.getLogger(__name__)

SERVICE_NAME = "lookout-mcp"
MCP_PATH = "/mcp"
INSTRUCTIONS = (
    "Lookout watches products for you and reports offers that meet your constraints. "
    "This server is a pre-alpha skeleton and has no tools yet."
)


def _transport_security(settings: Settings) -> TransportSecuritySettings | None:
    if not settings.mcp_allowed_hosts:
        return None  # the SDK protects loopback binds itself
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.mcp_allowed_hosts,
        allowed_origins=[f"https://{host}" for host in settings.mcp_allowed_hosts],
    )


def build_app(settings: Settings) -> Starlette:
    """Build the ASGI app. Each call returns an independent server."""
    mcp = MCPServer(name="lookout", version=__version__, instructions=INSTRUCTIONS)
    mcp_app = mcp.streamable_http_app(
        streamable_http_path=MCP_PATH,
        transport_security=_transport_security(settings),
        host=settings.mcp_host,
    )
    database_url = settings.require_database_url()
    engine: AsyncEngine | None = None

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def readyz(_: Request) -> JSONResponse:
        try:
            assert engine is not None
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:
            log.exception("readiness check failed")
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncGenerator[None]:
        nonlocal engine
        engine = create_engine(
            database_url,
            connect_timeout=settings.db_connect_timeout_seconds,
            command_timeout=settings.db_command_timeout_seconds,
        )
        try:
            await assert_rls_enforced(engine)
            # A mounted app's own lifespan never runs, so start the MCP session
            # manager here.
            async with mcp.session_manager.run():
                log.info("lookout-mcp ready on %s", MCP_PATH)
                yield
        finally:
            await engine.dispose()

    return Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/readyz", readyz, methods=["GET"]),
            Mount("/", app=mcp_app),
        ],
        lifespan=lifespan,
    )


class _Server(uvicorn.Server):
    @contextmanager
    def capture_signals(self) -> Generator[None]:
        # uvicorn re-raises a caught SIGTERM after shutting down, which turns a clean
        # exit into a signal death. Lookout handles signals itself (lookout.signals).
        yield


async def serve(
    settings: Settings,
    *,
    stop: asyncio.Event,
    sockets: Sequence[socket.socket] | None = None,
) -> None:
    """Serve until `stop` is set, then shut down gracefully.

    Raises RuntimeError if startup fails, e.g. the database role bypasses RLS.
    """
    config = uvicorn.Config(
        build_app(settings),
        host=settings.mcp_host,
        port=settings.mcp_port,
        lifespan="on",
        # Without a limit uvicorn waits forever for long-lived MCP streams
        # (subscriptions/listen), so a stop would end in SIGKILL.
        timeout_graceful_shutdown=settings.mcp_shutdown_timeout_seconds,
        log_config=None,
        log_level=settings.log_level.lower(),
    )
    server = _Server(config)

    async def watch_stop() -> None:
        await stop.wait()
        server.should_exit = True

    failed = RuntimeError("lookout-mcp failed to start; see the log above")
    watcher = asyncio.create_task(watch_stop())
    try:
        await server.serve(sockets=list(sockets) if sockets else None)
    except SystemExit as exc:  # uvicorn calls sys.exit() when startup fails
        raise failed from exc
    finally:
        watcher.cancel()
    if not server.started:
        raise failed


async def _main(settings: Settings) -> None:
    stop = asyncio.Event()
    install_shutdown_handlers(stop)
    await serve(settings, stop=stop)


def main() -> int:
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    provider = configure_tracing(settings, SERVICE_NAME)
    try:
        asyncio.run(_main(settings))
    except RuntimeError:
        log.exception("lookout-mcp failed")
        return 1
    finally:
        provider.shutdown()
    log.info("lookout-mcp stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
