"""Row-level security, exercised as the application role against real Postgres.

`rls_probe` is a fixture table, created by the owner role with the same
`tenant_rls_statements` helper a migration uses. It exists only while this module
runs and is not part of the schema.
"""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from lookout.db.engine import UnsafeDatabaseRoleError, assert_rls_enforced, create_engine
from lookout.db.rls import tenant_rls_statements
from lookout.db.tenancy import create_tenant, set_tenant, tenant_transaction
from lookout.ids import new_id
from tests.conftest import APP_ROLE, OWNER_ROLE, PgDatabase

pytestmark = pytest.mark.postgres

PROBE = "rls_probe"


@dataclass(frozen=True)
class Tenants:
    a: UUID
    b: UUID


async def insert_note(conn: AsyncConnection, tenant_id: UUID, note: str) -> None:
    await conn.execute(
        text(f"INSERT INTO {PROBE} (id, tenant_id, note) VALUES (:id, :tenant_id, :note)"),
        {"id": new_id(), "tenant_id": tenant_id, "note": note},
    )


async def notes(conn: AsyncConnection) -> list[str]:
    return list(await conn.scalars(text(f"SELECT note FROM {PROBE} ORDER BY note")))


@pytest.fixture(scope="module")
async def tenants(owner_engine: AsyncEngine) -> AsyncGenerator[Tenants]:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                f"""
                CREATE TABLE {PROBE} (
                    id uuid PRIMARY KEY,
                    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
                    note text NOT NULL
                )
                """
            )
        )
        for statement in tenant_rls_statements(PROBE, app_role=APP_ROLE):
            await conn.execute(text(statement))

    seeded = Tenants(
        a=await create_tenant(owner_engine, "tenant a"),
        b=await create_tenant(owner_engine, "tenant b"),
    )
    for tenant_id, tenant_notes in ((seeded.a, ["a1", "a2"]), (seeded.b, ["b1"])):
        async with tenant_transaction(owner_engine, tenant_id) as conn:
            for note in tenant_notes:
                await insert_note(conn, tenant_id, note)

    yield seeded

    async with owner_engine.begin() as conn:
        await conn.execute(text(f"DROP TABLE {PROBE}"))
    for tenant_id in (seeded.a, seeded.b):
        async with tenant_transaction(owner_engine, tenant_id) as conn:
            await conn.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": tenant_id})


async def test_tenant_reads_only_its_own_rows(app_engine: AsyncEngine, tenants: Tenants) -> None:
    async with tenant_transaction(app_engine, tenants.a) as conn:
        assert await notes(conn) == ["a1", "a2"]
    async with tenant_transaction(app_engine, tenants.b) as conn:
        assert await notes(conn) == ["b1"]


async def test_no_tenant_set_reads_zero_rows(app_engine: AsyncEngine, tenants: Tenants) -> None:
    async with app_engine.begin() as conn:
        assert await notes(conn) == []
        assert await conn.scalar(text("SELECT count(*) FROM tenants")) == 0


async def test_tenant_scope_ends_with_the_transaction(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    """A pooled connection must not carry the last tenant into its next transaction."""
    async with app_engine.connect() as conn:
        async with conn.begin():
            await set_tenant(conn, tenants.a)
            assert await notes(conn) == ["a1", "a2"]
        async with conn.begin():
            setting = await conn.scalar(text("SELECT current_setting('app.tenant_id', true)"))
            assert setting == ""
            assert await notes(conn) == []


async def test_cannot_insert_rows_for_another_tenant(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_transaction(app_engine, tenants.a) as conn:
            await insert_note(conn, tenants.b, "planted by a")


async def test_cannot_insert_without_a_tenant(app_engine: AsyncEngine, tenants: Tenants) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_engine.begin() as conn:
            await insert_note(conn, tenants.a, "no scope")


async def test_cannot_update_or_delete_another_tenants_rows(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    async with tenant_transaction(app_engine, tenants.a) as conn:
        updated = await conn.execute(
            text(f"UPDATE {PROBE} SET note = 'hijacked' WHERE tenant_id = :b"), {"b": tenants.b}
        )
        deleted = await conn.execute(
            text(f"DELETE FROM {PROBE} WHERE tenant_id = :b"), {"b": tenants.b}
        )
        assert updated.rowcount == 0
        assert deleted.rowcount == 0
    async with tenant_transaction(app_engine, tenants.b) as conn:
        assert await notes(conn) == ["b1"]


async def test_cannot_move_a_row_to_another_tenant(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_transaction(app_engine, tenants.a) as conn:
            await conn.execute(
                text(f"UPDATE {PROBE} SET tenant_id = :b WHERE tenant_id = :a"),
                {"a": tenants.a, "b": tenants.b},
            )


async def test_tenants_table_is_scoped_and_read_only(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    async with tenant_transaction(app_engine, tenants.a) as conn:
        assert list(await conn.scalars(text("SELECT id FROM tenants"))) == [tenants.a]
    with pytest.raises(DBAPIError, match="permission denied"):
        await create_tenant(app_engine, "self-service")


async def test_set_tenant_needs_a_transaction(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        with pytest.raises(RuntimeError, match="transaction"):
            await set_tenant(conn, new_id())


async def test_only_the_app_role_passes_the_startup_check(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, database: PgDatabase
) -> None:
    await assert_rls_enforced(app_engine)
    with pytest.raises(UnsafeDatabaseRoleError, match="owns tables"):
        await assert_rls_enforced(owner_engine)
    admin = create_engine(database.admin_url)
    try:
        with pytest.raises(UnsafeDatabaseRoleError, match="bypasses"):
            await assert_rls_enforced(admin)
    finally:
        await admin.dispose()


@pytest.mark.parametrize(
    ("granted", "message"),
    [("owner role", "owns tables"), ("BYPASSRLS role", "bypasses")],
)
async def test_startup_check_follows_role_membership(
    admin_engine: AsyncEngine, database: PgDatabase, granted: str, message: str
) -> None:
    """A plain role that is a member of the owner (or of a BYPASSRLS role) can act
    with that role's privileges, so it must fail the check too."""
    suffix = new_id().hex[:16]
    member, bypasser = f"lookout_test_member_{suffix}", f"lookout_test_bypass_{suffix}"
    statements = [f"CREATE ROLE {member} LOGIN PASSWORD '{member}' NOSUPERUSER NOBYPASSRLS"]
    if granted == "owner role":
        statements.append(f"GRANT {OWNER_ROLE} TO {member}")
    else:
        statements += [f"CREATE ROLE {bypasser} NOLOGIN BYPASSRLS", f"GRANT {bypasser} TO {member}"]
    url = make_url(database.app_url).set(username=member, password=member)
    engine = create_engine(url.render_as_string(hide_password=False))
    try:
        async with admin_engine.connect() as conn:
            for statement in statements:
                await conn.execute(text(statement))
        with pytest.raises(UnsafeDatabaseRoleError, match=message):
            await assert_rls_enforced(engine)
    finally:
        await engine.dispose()
        async with admin_engine.connect() as conn:
            await conn.execute(text(f"DROP ROLE IF EXISTS {member}"))
            await conn.execute(text(f"DROP ROLE IF EXISTS {bypasser}"))
