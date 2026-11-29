"""Async SQLAlchemy engines over asyncpg."""

from typing import Any

from sqlalchemy import URL, make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

_ASYNC_DRIVER = "postgresql+asyncpg"

DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_COMMAND_TIMEOUT = 30.0


class UnsafeDatabaseRoleError(RuntimeError):
    """The application role could read past row-level security."""


def async_url(url: str) -> URL:
    """Turn a libpq-style `postgresql://` URL into one asyncpg accepts.

    SQLAlchemy passes every query parameter to `asyncpg.connect()` as a keyword.
    asyncpg calls libpq's `sslmode` `ssl` (same values), so hosted-Postgres URLs
    ending in `?sslmode=require` are rewritten instead of failing with TypeError.
    """
    parsed = make_url(url)
    if parsed.drivername in ("postgresql", "postgres"):
        parsed = parsed.set(drivername=_ASYNC_DRIVER)
    sslmode = parsed.query.get("sslmode")
    if sslmode is not None:
        parsed = parsed.difference_update_query(["sslmode"])
        if "ssl" not in parsed.query:
            parsed = parsed.update_query_dict({"ssl": sslmode})
    return parsed


def create_engine(
    url: str,
    *,
    connect_timeout: float | None = DEFAULT_CONNECT_TIMEOUT,
    command_timeout: float | None = DEFAULT_COMMAND_TIMEOUT,
    **kwargs: Any,
) -> AsyncEngine:
    """Create an engine with bounded connect and statement times.

    Without them an unreachable database stalls shutdown and health checks for
    asyncpg's 60 s default. Pass `command_timeout=None` for migrations.
    """
    connect_args: dict[str, Any] = {}
    if connect_timeout is not None:
        connect_args["timeout"] = connect_timeout
    if command_timeout is not None:
        connect_args["command_timeout"] = command_timeout
    connect_args.update(kwargs.pop("connect_args", {}))
    kwargs.setdefault("pool_pre_ping", True)
    return create_async_engine(async_url(url), connect_args=connect_args, **kwargs)


async def assert_rls_enforced(engine: AsyncEngine) -> None:
    """Refuse to run as a role that row-level security does not constrain.

    Superusers and BYPASSRLS roles skip every policy. A table owner is still bound
    by FORCE ROW LEVEL SECURITY, but can switch it off, so the app must not own
    tables either. Each check also covers roles reachable through membership,
    since a member can act with the privileges of the role it belongs to.
    """
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT r.rolname,
                           EXISTS (
                               SELECT 1 FROM pg_roles s
                               WHERE (s.rolsuper OR s.rolbypassrls)
                                 AND pg_has_role(r.oid, s.oid, 'MEMBER')
                           ) AS bypasses_rls,
                           EXISTS (
                               SELECT 1 FROM pg_class c
                               WHERE c.relkind IN ('r', 'p')
                                 AND c.relnamespace = 'public'::regnamespace
                                 AND pg_has_role(r.oid, c.relowner, 'MEMBER')
                           ) AS owns_tables
                    FROM pg_roles r
                    WHERE r.rolname = current_user
                    """
                )
            )
        ).one()
    if row.bypasses_rls:
        raise UnsafeDatabaseRoleError(
            f"database role {row.rolname!r} bypasses row-level security (directly or "
            "through role membership); connect as the application role instead"
        )
    if row.owns_tables:
        raise UnsafeDatabaseRoleError(
            f"database role {row.rolname!r} owns tables in the public schema (directly or "
            "through role membership); connect as the application role, not the migration role"
        )
