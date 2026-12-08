#!/bin/bash
# Runs once on first PostgreSQL container start (docker-entrypoint-initdb.d).
# Creates the pg_stat_statements extension and a least-privilege monitoring role
# for postgres_exporter. The application role is POSTGRES_USER (owner of the lab DB).
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${EXPORTER_DB_USER:-dbguard_exporter}') THEN
      CREATE ROLE ${EXPORTER_DB_USER:-dbguard_exporter} LOGIN PASSWORD '${EXPORTER_DB_PASSWORD:-exporter_change_me}';
    END IF;
  END
  \$\$;
  GRANT pg_monitor TO ${EXPORTER_DB_USER:-dbguard_exporter};
  GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO ${EXPORTER_DB_USER:-dbguard_exporter};
EOSQL
