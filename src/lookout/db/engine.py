"""Async SQLAlchemy engines over asyncpg."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

_ASYNC_SCHEME = "postgresql+asyncpg://"


class UnsafeDatabaseRoleError(RuntimeError):
    """The application role could read past row-level security."""


def async_url(url: str) -> str:
    """Accept a plain `postgresql://` URL and point SQLAlchemy at asyncpg."""
    for scheme in ("postgresql://", "postgres://"):
        if url.startswith(scheme):
            return _ASYNC_SCHEME + url.removeprefix(scheme)
    return url


def create_engine(url: str, **kwargs: Any) -> AsyncEngine:
    kwargs.setdefault("pool_pre_ping", True)
    return create_async_engine(async_url(url), **kwargs)


async def assert_rls_enforced(engine: AsyncEngine) -> None:
    """Refuse to run as a role that row-level security does not constrain.

    Superusers and BYPASSRLS roles skip every policy. A table owner is still bound
    by FORCE ROW LEVEL SECURITY, but can switch it off, so the app must not own
    tables either.
    """
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT r.rolname, r.rolsuper, r.rolbypassrls,
                           EXISTS (
                               SELECT 1 FROM pg_class c
                               WHERE c.relowner = r.oid AND c.relkind IN ('r', 'p')
                                 AND c.relnamespace = 'public'::regnamespace
                           ) AS owns_tables
                    FROM pg_roles r
                    WHERE r.rolname = current_user
                    """
                )
            )
        ).one()
    if row.rolsuper or row.rolbypassrls:
        raise UnsafeDatabaseRoleError(
            f"database role {row.rolname!r} bypasses row-level security; "
            "connect as the application role instead"
        )
    if row.owns_tables:
        raise UnsafeDatabaseRoleError(
            f"database role {row.rolname!r} owns tables in the public schema; "
            "connect as the application role, not the migration role"
        )
