"""Shared fixtures.

Database tests run against a real Postgres server (no mocks). Point
LOOKOUT_TEST_ADMIN_DATABASE_URL at a superuser connection; the default matches
`docker compose up postgres`. The suite creates two roles, a throwaway database
per session, and drops the database afterwards:

- `lookout_test_owner` owns the schema and runs migrations.
- `lookout_test_app` is the application role. It is NOSUPERUSER NOBYPASSRLS and owns
  nothing, so row-level security applies to it exactly as in production.

Without a reachable server the database tests are skipped, except under CI=true,
where they fail.
"""

import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import pytest
from alembic import command
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncEngine

from lookout.db.engine import create_engine
from lookout.db.migrate import alembic_config
from lookout.ids import new_id

DEFAULT_ADMIN_URL = "postgresql://postgres:postgres@localhost:5432/postgres"
OWNER_ROLE = "lookout_test_owner"
APP_ROLE = "lookout_test_app"
OWNER_PASSWORD = "lookout_test_owner"
APP_PASSWORD = "lookout_test_app"


def _with_credentials(url: str, user: str, password: str, database: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "localhost"
    netloc = f"{user}:{password}@{host}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, f"/{database}", parts.query, ""))


@dataclass(frozen=True)
class PgDatabase:
    name: str
    owner_url: str
    app_url: str
    admin_url: str


DatabaseFactory = Callable[[], Awaitable[PgDatabase]]


def _admin_url() -> str:
    return os.environ.get("LOOKOUT_TEST_ADMIN_DATABASE_URL", DEFAULT_ADMIN_URL)


@pytest.fixture(scope="session")
async def admin_engine() -> AsyncGenerator[AsyncEngine]:
    engine = create_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:  # any connection failure means "no server"
        await engine.dispose()
        message = f"Postgres not reachable at LOOKOUT_TEST_ADMIN_DATABASE_URL: {exc!r}"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)
    async with engine.connect() as conn:
        for role, password in ((OWNER_ROLE, OWNER_PASSWORD), (APP_ROLE, APP_PASSWORD)):
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}
            )
            verb = "ALTER" if exists else "CREATE"
            await conn.execute(
                text(
                    f"{verb} ROLE {role} LOGIN PASSWORD '{password}' "
                    "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
                )
            )
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def create_database(admin_engine: AsyncEngine) -> AsyncGenerator[DatabaseFactory]:
    """Create empty databases owned by the owner role; drop them at session end."""
    created: list[str] = []

    async def factory() -> PgDatabase:
        name = f"lookout_test_{new_id().hex}"
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{name}" OWNER {OWNER_ROLE}'))
        created.append(name)
        admin = _admin_url()
        return PgDatabase(
            name=name,
            owner_url=_with_credentials(admin, OWNER_ROLE, OWNER_PASSWORD, name),
            app_url=_with_credentials(admin, APP_ROLE, APP_PASSWORD, name),
            admin_url=_with_credentials(
                admin, urlsplit(admin).username or "postgres", urlsplit(admin).password or "", name
            ),
        )

    yield factory
    async with admin_engine.connect() as conn:
        for name in created:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


async def run_migration(owner: AsyncEngine, action: str, revision: str) -> None:
    """Run `alembic upgrade|downgrade` on a connection from `owner`."""

    def migrate(sync_conn: Connection) -> None:
        config = alembic_config(app_role=APP_ROLE, connection=sync_conn)
        getattr(command, action)(config, revision)

    async with owner.begin() as conn:
        await conn.run_sync(migrate)


@pytest.fixture(scope="session")
async def database(create_database: DatabaseFactory) -> PgDatabase:
    """A database migrated to head, shared by the session."""
    db = await create_database()
    owner = create_engine(db.owner_url)
    try:
        await run_migration(owner, "upgrade", "head")
    finally:
        await owner.dispose()
    return db


@pytest.fixture(scope="session")
async def owner_engine(database: PgDatabase) -> AsyncGenerator[AsyncEngine]:
    engine = create_engine(database.owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def app_engine(database: PgDatabase) -> AsyncGenerator[AsyncEngine]:
    engine = create_engine(database.app_url)
    yield engine
    await engine.dispose()
