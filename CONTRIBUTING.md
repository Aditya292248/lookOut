# Contributing to Lookout

Lookout is pre-alpha. The plan, and what each pull request delivers, is in [docs/roadmap.md](docs/roadmap.md). The JSON contracts are described in [docs/contracts.md](docs/contracts.md).

## Setup

You need [uv](https://docs.astral.sh/uv/) and, for the database tests, Docker or any Postgres 17 server.

```sh
uv sync            # creates .venv with Python 3.12+ and the pinned dev tools
```

## Checks

CI runs exactly these, and a clean checkout must pass all of them:

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pyright --pythonplatform Linux   # CI runs on Linux; catches Windows-only APIs
uv run pytest
uv run --script scripts/validate_contracts.py
uvx check-jsonschema==0.40.0 --schemafile contracts/schemas/pricing.schema.json \
  contracts/testdata/pricing/_defaults.json contracts/testdata/pricing/*/*.json
docker build .
```

CI also starts the compose stack, checks `/readyz` and the worker log, then stops both services and requires exit code 0.

### Database tests

Tests that touch the database run against real Postgres, never a mock. Start one:

```sh
docker compose up -d postgres
uv run pytest
```

The suite connects as a superuser through `LOOKOUT_TEST_ADMIN_DATABASE_URL` (default `postgresql://postgres:postgres@localhost:5432/postgres`, which matches compose). It creates the roles `lookout_test_owner` and `lookout_test_app`, creates a throwaway database per run, migrates it with the owner role, runs the tests as the application role, and drops the database at the end.

Without a reachable server the database tests are skipped. With `CI=true` they fail instead, so CI cannot pass by skipping them.

## Running the stack

```sh
docker compose up --build
```

This starts `postgres`, runs `migrate` once, then starts `mcp` (Streamable HTTP at `http://127.0.0.1:8000/mcp`, plus `/healthz` and `/readyz`) and `worker`. The image is the same for every process; the command picks one: `lookout-mcp` (default), `lookout-worker` or `lookout-migrate upgrade head`.

To run a process outside Docker against the compose database:

```sh
DATABASE_URL=postgresql://lookout_app:lookout_app@localhost:5432/lookout uv run lookout-mcp
```

### Configuration

| Variable | Used by | Meaning |
|---|---|---|
| `DATABASE_URL` | mcp, worker | Application role connection (`postgresql://…`). A libpq `sslmode` parameter is passed to asyncpg as `ssl`. |
| `MIGRATIONS_DATABASE_URL` | migrate | Schema owner connection. |
| `LOOKOUT_DB_APP_ROLE` | migrate | Role that migrations grant table access to (default `lookout_app`). |
| `LOOKOUT_MCP_HOST`, `LOOKOUT_MCP_PORT` | mcp | Bind address (default `127.0.0.1:8000`; the image uses `0.0.0.0`). |
| `LOOKOUT_MCP_ALLOWED_HOSTS` | mcp | JSON list of accepted `Host` headers when not bound to loopback. |
| `LOOKOUT_MCP_SHUTDOWN_TIMEOUT_SECONDS` | mcp | How long a stop waits for open MCP streams before closing them (default 5). |
| `LOOKOUT_WORKER_POLL_SECONDS` | worker | Loop interval (default 30). |
| `LOOKOUT_DB_CONNECT_TIMEOUT_SECONDS`, `LOOKOUT_DB_COMMAND_TIMEOUT_SECONDS` | mcp, worker | Database connect and statement limits (defaults 5 and 30). Migrations have no statement limit. |
| `LOOKOUT_LOG_LEVEL` | all | `DEBUG`, `INFO` (default), `WARNING`, `ERROR`. |
| `OTEL_TRACES_EXPORTER` | mcp, worker | `none` (default), `console` or `otlp`. |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME` | mcp, worker | Standard OpenTelemetry settings. |

## Database

### Access layer

Lookout uses **SQLAlchemy 2 (async, Core) on the asyncpg driver**. Alembic is built on SQLAlchemy, so using it for the application too gives one connection stack for migrations and runtime instead of two. Queries use Core (`text()` and expressions); there is no ORM session. asyncpg underneath keeps the fast native protocol.

### IDs

Primary keys are UUIDv7 from `lookout.ids.new_id()` (the `uuid-utils` package, returning a standard `uuid.UUID`). They are time-ordered, so inserts stay at the right edge of indexes, and the application creates them before writing, which decision 5 in the roadmap relies on. Python's own `uuid.uuid7()` needs 3.14 and Postgres's `uuidv7()` needs 18, so neither is used yet.

### Roles

| Role | Connects as | Can |
|---|---|---|
| owner (`lookout_owner`) | `lookout-migrate` | Own the schema, run DDL. |
| application (`lookout_app`) | `lookout-mcp`, `lookout-worker` | Read and write tenant rows granted by migrations. Not a superuser, no `BYPASSRLS`, owns no tables. |

Postgres skips row-level security for superusers and `BYPASSRLS` roles, and a table owner could turn off `FORCE`. Both entry points therefore check their role at startup (`lookout.db.engine.assert_rls_enforced`) and refuse to run as anything but a constrained role. The check also follows role membership, so a role granted the owner role (or a `BYPASSRLS` role) is refused too. Compose creates both roles in `deploy/postgres/initdb/`.

### The RLS pattern every table follows

Roadmap decision 8: every row carries `tenant_id`, enforced by Postgres. Each new table must:

1. Have `tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE`, indexed. Use `lookout.db.rls.tenant_id_column()`.
2. Enable **and force** row-level security, add the `tenant_isolation` policy, and grant the application role exactly the privileges it needs. Use `lookout.db.rls.tenant_rls_statements()`.

```python
import sqlalchemy as sa
from alembic import op

from lookout.db.rls import configured_app_role, tenant_id_column, tenant_rls_statements


def upgrade() -> None:
    op.create_table(
        "targets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        tenant_id_column(),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    for statement in tenant_rls_statements("targets", app_role=configured_app_role()):
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("targets")
```

The policy is

```sql
USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
```

`current_setting(..., true)` returns NULL when the setting was never set, and `NULLIF(…, '')` covers a pooled connection whose last tenant transaction has ended. Either way the comparison is NULL and the query sees zero rows instead of failing. `tenants` itself follows the same pattern on its `id` column, with `SELECT` only for the application role.

`tests/test_migrations.py::test_every_table_follows_the_tenant_pattern` inspects the catalog and fails if any table in `public` lacks forced RLS, the policy, or the tenant foreign key, or is owned by the application role. A migration that skips the pattern cannot pass CI.

### Querying as a tenant

Open every tenant-scoped unit of work with `lookout.db.tenancy.tenant_transaction(engine, tenant_id)`. It runs `set_config('app.tenant_id', …, true)`, which is `SET LOCAL` with a bind parameter, so the scope ends with the transaction and never leaks to the next user of a pooled connection. Never use a session-level `SET app.tenant_id`.

`lookout.db.tenancy.create_tenant()` inserts a tenant by scoping the transaction to the new tenant's own ID. It needs a role with `INSERT` on `tenants`, which the application role does not have.

A data migration that must touch every tenant's rows either loops over tenants with `SET LOCAL`, or runs `ALTER TABLE … NO FORCE ROW LEVEL SECURITY` and turns it back on in the same migration.

### Writing migrations

```sh
MIGRATIONS_DATABASE_URL=postgresql://lookout_owner:lookout_owner@localhost:5432/lookout \
  uv run alembic revision --rev-id 0002 -m "targets"
```

Revision IDs are sequential four-digit numbers. Never edit a migration that has been merged; add a new one. Every migration needs a working `downgrade()`. The round-trip test runs upgrade, downgrade to base, and upgrade again.

## Tracing

`lookout.telemetry.start_span(name, tenant_id=…, target_id=…, run_id=…)` starts a span carrying `lookout.tenant_id`, `lookout.target_id` and `lookout.run_id`. Pass whichever IDs the code knows. Nothing is exported unless `OTEL_TRACES_EXPORTER` is set.

## Commits and pull requests

- Plain commit messages: a short imperative subject line (about 72 characters at most), then a body that says why when it isn't obvious.
- No Conventional Commits prefixes, emoji, or generated trailers.
- One logical change per commit. Keep pull requests to one roadmap item.

By contributing you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
