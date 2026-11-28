#!/bin/sh
# Runs once, when the postgres container initializes an empty data directory.
#
# lookout_owner owns the schema and runs migrations (MIGRATIONS_DATABASE_URL).
# lookout_app is what the MCP server and workers connect as (DATABASE_URL). It is
# not a superuser, cannot bypass RLS and owns nothing, so every policy applies.
set -e

psql --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     --set owner_password="$LOOKOUT_OWNER_PASSWORD" \
     --set app_password="$LOOKOUT_APP_PASSWORD" <<'SQL'
CREATE ROLE lookout_owner LOGIN PASSWORD :'owner_password'
    NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE ROLE lookout_app LOGIN PASSWORD :'app_password'
    NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE DATABASE lookout OWNER lookout_owner;
SQL
