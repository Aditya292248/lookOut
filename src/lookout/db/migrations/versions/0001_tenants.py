"""Tenants, and the row-level security pattern every later table follows.

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from lookout.db.rls import configured_app_role, tenant_rls_statements

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 200", name="tenants_name_length"),
    )
    # A tenant sees only its own row. The application role may read it but not
    # create, rename or delete tenants.
    for statement in tenant_rls_statements(
        "tenants", app_role=configured_app_role(), column="id", grants=("SELECT",)
    ):
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("tenants")
