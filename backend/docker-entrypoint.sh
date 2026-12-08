#!/bin/sh
# api   : wait for PostgreSQL, run migrations, seed if empty, start uvicorn (single worker:
#         simulation and k6 state is held in-process).
# agent : wait for PostgreSQL and migrations, then run the monitoring agent loop.
set -e

wait_for_db() {
  echo "waiting for PostgreSQL..."
  until python -c "
import sys, psycopg
from app.core.config import get_settings
try:
    psycopg.connect(get_settings().psycopg_dsn, connect_timeout=3).close()
except Exception as e:
    sys.exit(1)
"; do sleep 2; done
  echo "PostgreSQL is reachable"
}

case "$1" in
  api)
    wait_for_db
    alembic upgrade head
    python -m app.database.seed --scale "${SEED_SCALE:-small}"
    exec uvicorn app.main:app --host 0.0.0.0 --port "${API_PORT:-8000}" --workers 1 --proxy-headers
    ;;
  agent)
    wait_for_db
    until python -c "
import sys
from sqlalchemy import text
from app.database.session import engine
with engine.connect() as c:
    sys.exit(0 if c.execute(text(\"SELECT to_regclass('public.agent_status')\")).scalar() else 1)
" 2>/dev/null; do echo "waiting for migrations..."; sleep 3; done
    exec python -m app.agent.runner
    ;;
  seed)
    wait_for_db
    exec python -m app.database.seed --scale "${2:-small}" --force
    ;;
  *)
    exec "$@"
    ;;
esac
