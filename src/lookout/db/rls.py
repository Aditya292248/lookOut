"""The row-level security pattern every tenant table follows.

Use these from Alembic migrations:

    op.create_table("widgets", sa.Column("id", sa.Uuid, primary_key=True), tenant_id_column(), ...)
    for statement in tenant_rls_statements("widgets", app_role=configured_app_role()):
        op.execute(statement)

The policy expression reads `app.tenant_id` with `missing_ok` and maps the empty
string to NULL, so a connection that never set a tenant (or whose last tenant
transaction ended) matches no rows instead of raising.

Treat the generated SQL as append-only: an applied migration re-run on a new
database must produce the same schema. Change the pattern with a new helper and a
new migration, never by editing this one in place.
"""

import re
from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa

POLICY_NAME = "tenant_isolation"
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
DEFAULT_GRANTS = ("SELECT", "INSERT", "UPDATE", "DELETE")

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_PRIVILEGES = frozenset(DEFAULT_GRANTS)


def _identifier(name: str) -> str:
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"not a plain lower-case SQL identifier: {name!r}")
    return name


def tenant_id_column() -> sa.Column[UUID]:
    """`tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE`, indexed."""
    return sa.Column(
        "tenant_id",
        sa.Uuid(),
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def tenant_rls_statements(
    table: str,
    *,
    app_role: str,
    column: str = "tenant_id",
    grants: Sequence[str] = DEFAULT_GRANTS,
) -> list[str]:
    """SQL that enables and forces RLS on `table` and grants `app_role` access."""
    t, c, role = _identifier(table), _identifier(column), _identifier(app_role)
    bad = set(grants) - _PRIVILEGES
    if bad or not grants:
        raise ValueError(f"unsupported grants: {sorted(bad) or 'none given'}")
    check = f"{c} = {CURRENT_TENANT}"
    return [
        f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY {POLICY_NAME} ON {t} USING ({check}) WITH CHECK ({check})",
        f"GRANT {', '.join(grants)} ON {t} TO {role}",
    ]


def configured_app_role() -> str:
    """The application role for the running migration (see migrations/env.py)."""
    from alembic import op  # only valid inside a migration

    config = op.get_context().config
    if config is None or "app_role" not in config.attributes:
        raise RuntimeError("migrations must run through lookout.db.migrate or alembic env.py")
    return str(config.attributes["app_role"])
