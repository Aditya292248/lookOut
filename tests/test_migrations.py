import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from lookout.db.engine import create_engine
from lookout.db.rls import POLICY_NAME
from tests._processes import spawn
from tests.conftest import APP_ROLE, DatabaseFactory, run_migration

pytestmark = pytest.mark.postgres


async def public_tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        return set(rows)


async def test_upgrade_downgrade_round_trip(create_database: DatabaseFactory) -> None:
    db = await create_database()
    owner = create_engine(db.owner_url)
    try:
        await run_migration(owner, "upgrade", "head")
        assert await public_tables(owner) == {"alembic_version", "tenants"}

        await run_migration(owner, "downgrade", "base")
        assert await public_tables(owner) == {"alembic_version"}

        await run_migration(owner, "upgrade", "head")
        assert await public_tables(owner) == {"alembic_version", "tenants"}
    finally:
        await owner.dispose()


async def test_every_table_follows_the_tenant_pattern(owner_engine: AsyncEngine) -> None:
    """Guard for every future migration: RLS on, forced, policy present, tenant FK, not
    owned by the app role. `tenants` is scoped by its own `id`."""
    query = text(
        """
        SELECT c.relname,
               c.relrowsecurity AS rls,
               c.relforcerowsecurity AS forced,
               EXISTS (SELECT 1 FROM pg_policy p
                       WHERE p.polrelid = c.oid AND p.polname = :policy) AS has_policy,
               pg_get_userbyid(c.relowner) AS owner,
               EXISTS (
                   SELECT 1
                   FROM pg_constraint k
                   JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY (k.conkey)
                   WHERE k.conrelid = c.oid AND k.contype = 'f'
                     AND k.confrelid = 'tenants'::regclass
                     AND a.attname = 'tenant_id' AND a.attnotnull
                     AND cardinality(k.conkey) = 1
               ) AS tenant_fk
        FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace
          AND c.relkind IN ('r', 'p')
          AND c.relname <> 'alembic_version'
        ORDER BY c.relname
        """
    )
    async with owner_engine.connect() as conn:
        rows = (await conn.execute(query, {"policy": POLICY_NAME})).all()

    assert rows, "expected at least the tenants table"
    for row in rows:
        assert row.rls, f"{row.relname}: row-level security is not enabled"
        assert row.forced, f"{row.relname}: row-level security is not forced"
        assert row.has_policy, f"{row.relname}: missing policy {POLICY_NAME}"
        assert row.owner != APP_ROLE, f"{row.relname}: owned by the application role"
        if row.relname != "tenants":
            assert row.tenant_fk, f"{row.relname}: needs tenant_id NOT NULL REFERENCES tenants"


async def test_lookout_migrate_cli(create_database: DatabaseFactory) -> None:
    db = await create_database()
    proc = await spawn(
        "lookout-migrate",
        {"MIGRATIONS_DATABASE_URL": db.owner_url, "LOOKOUT_DB_APP_ROLE": APP_ROLE},
        "upgrade",
        "head",
    )
    out, _ = await proc.communicate()
    assert proc.returncode == 0, out.decode(errors="replace")

    owner = create_engine(db.owner_url)
    try:
        assert await public_tables(owner) == {"alembic_version", "tenants"}
    finally:
        await owner.dispose()
