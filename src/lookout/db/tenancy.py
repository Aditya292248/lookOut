"""Tenant-scoped transactions.

Every tenant table's RLS policy compares `tenant_id` with the `app.tenant_id`
setting. These helpers set it with `set_config(..., is_local => true)`, which is
`SET LOCAL` with a bind parameter: the value lasts until the transaction ends, so a
pooled connection never carries one tenant's scope into the next checkout.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from lookout.ids import new_id

TENANT_SETTING = "app.tenant_id"


async def set_tenant(conn: AsyncConnection, tenant_id: UUID) -> None:
    """Scope the connection's current transaction to one tenant."""
    if not conn.in_transaction():
        raise RuntimeError("set_tenant needs an open transaction; SET LOCAL would be a no-op")
    await conn.execute(
        text("SELECT set_config(:name, :value, true)"),
        {"name": TENANT_SETTING, "value": str(tenant_id)},
    )


@asynccontextmanager
async def tenant_transaction(
    engine: AsyncEngine, tenant_id: UUID
) -> AsyncGenerator[AsyncConnection]:
    """Open a transaction that can see and write only `tenant_id`'s rows."""
    async with engine.begin() as conn:
        await set_tenant(conn, tenant_id)
        yield conn


async def create_tenant(engine: AsyncEngine, name: str) -> UUID:
    """Insert a tenant and return its ID.

    `tenants` is under the same RLS as every other table, so the insert runs scoped
    to the new tenant's own ID. The application role has SELECT only on `tenants`;
    this needs a role with INSERT (the migration role, or an admin role from PR 06).
    """
    tenant_id = new_id()
    async with tenant_transaction(engine, tenant_id) as conn:
        await conn.execute(
            text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
            {"id": tenant_id, "name": name},
        )
    return tenant_id
