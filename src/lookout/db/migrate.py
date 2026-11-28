"""`lookout-migrate`: run Alembic migrations bundled with the package.

    lookout-migrate upgrade [REVISION]     # default: head
    lookout-migrate downgrade REVISION     # e.g. -1, base
    lookout-migrate current

Connects with MIGRATIONS_DATABASE_URL (the schema owner) and grants table access to
LOOKOUT_DB_APP_ROLE.
"""

import argparse
import logging
import sys
from collections.abc import Sequence

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection

from lookout.settings import Settings

SCRIPT_LOCATION = "lookout.db:migrations"


def alembic_config(
    *,
    app_role: str,
    database_url: str | None = None,
    connection: Connection | None = None,
) -> Config:
    """Build an Alembic config without alembic.ini.

    Pass `connection` to run on an existing connection (for example from
    `AsyncConnection.run_sync`), or `database_url` to let env.py connect.
    Values go through `attributes`, never the ini parser, so URLs with `%` survive.
    """
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION)
    config.attributes["app_role"] = app_role
    if connection is not None:
        config.attributes["connection"] = connection
    if database_url is not None:
        config.attributes["database_url"] = database_url
    return config


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lookout-migrate", description="Run Lookout database migrations."
    )
    sub = parser.add_subparsers(dest="action", required=True)
    up = sub.add_parser("upgrade")
    up.add_argument("revision", nargs="?", default="head")
    down = sub.add_parser("downgrade")
    down.add_argument("revision")
    sub.add_parser("current")
    args = parser.parse_args(argv)

    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s %(message)s")
    config = alembic_config(
        app_role=settings.db_app_role,
        database_url=settings.require_migrations_database_url(),
    )
    match args.action:
        case "upgrade":
            command.upgrade(config, args.revision)
        case "downgrade":
            command.downgrade(config, args.revision)
        case _:
            command.current(config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
