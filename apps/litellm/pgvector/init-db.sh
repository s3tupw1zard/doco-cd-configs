#!/bin/sh
# Run only by the official PostgreSQL entrypoint on a new vector volume.
# The application role must not be a database superuser.
(
    set -eu
    : "${PGVECTOR_DB_PASSWORD:?application password required}"
    psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
\getenv app_password PGVECTOR_DB_PASSWORD
CREATE ROLE vector_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'app_password';
REVOKE CONNECT ON DATABASE vectors FROM PUBLIC;
GRANT CONNECT ON DATABASE vectors TO vector_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO vector_app;
SQL
)
