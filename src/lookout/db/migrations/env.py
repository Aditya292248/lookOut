"""Alembic environment.

Runs on a connection handed in through `config.attributes["connection"]` when there
is one (tests, `lookout.db.migrate.alembic_config`), otherwise opens its own async
engine from `attributes["database_url"]` or MIGRATIONS_DATABASE_URL.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, pool

from lookout.db.engine import create_engine
from lookout.settings import Settings

config = context.config


if "app_role" not in config.attributes:
    config.attributes["app_role"] = Settings().db_app_role


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async(url: str) -> None:
    # No statement timeout: a migration may legitimately run for a long time.
    engine = create_engine(url, poolclass=pool.NullPool, command_timeout=None)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
            await connection.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline (--sql) migrations are not supported")

shared = config.attributes.get("connection")
if isinstance(shared, Connection):
    _run(shared)
else:
    url = config.attributes.get("database_url") or Settings().require_migrations_database_url()
    asyncio.run(_run_async(url))
