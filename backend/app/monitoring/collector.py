"""Controlled SQL collector for PostgreSQL statistics.

Every function here reads real catalog/statistics views. Metric sources:
  * pg_stat_activity     -> connections, session states, running/slow queries, wait events
  * pg_stat_database     -> commits, rollbacks, blocks read/hit, deadlocks, temp files
  * pg_settings          -> max_connections
  * pg_locks + pg_blocking_pids() -> lock waits, blocked/blocking sessions
  * pg_stat_statements   -> cumulative execution time / calls (if the extension is available)
  * pg_postmaster_start_time(), pg_database_size()

The collector uses its own small, dedicated engine so monitoring keeps working (and can
report failures) even when the API pool is saturated by a simulation.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.config import get_settings
from app.database.session import make_engine
from app.services.masking import mask_sql

settings = get_settings()

_engine_lock = threading.Lock()
_engine: Engine | None = None
_pgss_available: bool | None = None


def monitor_engine() -> Engine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = make_engine("dbguard-monitor", pool_size=3, max_overflow=2,
                                  pool_timeout=5, statement_timeout_ms=5000)
        return _engine


def _rows(sql: str, params: dict | None = None) -> list[dict[str, Any]]:
    with monitor_engine().connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql), params or {})]


def _one(sql: str, params: dict | None = None) -> dict[str, Any]:
    rows = _rows(sql, params)
    return rows[0] if rows else {}


def ping() -> tuple[bool, float | None, str | None]:
    t0 = time.perf_counter()
    try:
        with monitor_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, round((time.perf_counter() - t0) * 1000, 2), None
    except Exception as exc:  # noqa: BLE001
        return False, None, f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"


def pg_stat_statements_available() -> bool:
    global _pgss_available
    if _pgss_available is None:
        try:
            _one("SELECT 1 FROM pg_stat_statements LIMIT 1")
            _pgss_available = True
        except Exception:  # noqa: BLE001
            _pgss_available = False
    return _pgss_available


def database_info() -> dict[str, Any]:
    return _one("""
        SELECT current_database() AS database_name,
               split_part(version(), ' on ', 1) AS version,
               pg_postmaster_start_time() AS started_at,
               extract(epoch FROM now() - pg_postmaster_start_time())::bigint AS uptime_s,
               pg_database_size(current_database()) AS size_bytes,
               (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections,
               (SELECT setting::int FROM pg_settings WHERE name = 'superuser_reserved_connections')
                   AS reserved_connections,
               current_setting('statement_timeout') AS statement_timeout
    """)


def connection_stats() -> dict[str, Any]:
    row = _one("""
        SELECT count(*) FILTER (WHERE backend_type = 'client backend') AS total,
               count(*) FILTER (WHERE backend_type = 'client backend' AND state = 'active') AS active,
               count(*) FILTER (WHERE backend_type = 'client backend' AND state = 'idle') AS idle,
               count(*) FILTER (WHERE backend_type = 'client backend'
                                AND state LIKE 'idle in transaction%') AS idle_in_transaction,
               count(*) FILTER (WHERE backend_type = 'client backend' AND wait_event_type = 'Lock')
                   AS waiting,
               (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections
        FROM pg_stat_activity
    """)
    by_app = _rows("""
        SELECT coalesce(nullif(application_name, ''), '(none)') AS application_name,
               count(*) AS connections,
               count(*) FILTER (WHERE state = 'active') AS active
        FROM pg_stat_activity WHERE backend_type = 'client backend'
        GROUP BY 1 ORDER BY 2 DESC LIMIT 15
    """)
    by_state = _rows("""
        SELECT coalesce(state, 'unknown') AS state, count(*) AS connections
        FROM pg_stat_activity WHERE backend_type = 'client backend'
        GROUP BY 1 ORDER BY 2 DESC
    """)
    mc = row.get("max_connections") or 0
    row["utilization_pct"] = round(100.0 * row["total"] / mc, 2) if mc else None
    row["by_application"] = by_app
    row["by_state"] = by_state
    return row


def database_counters() -> dict[str, Any]:
    return _one("""
        SELECT xact_commit, xact_rollback, blks_read, blks_hit, tup_returned, tup_fetched,
               tup_inserted, tup_updated, tup_deleted, conflicts, temp_files, temp_bytes,
               deadlocks, numbackends, stats_reset,
               CASE WHEN blks_hit + blks_read > 0
                    THEN round(100.0 * blks_hit / (blks_hit + blks_read), 3) END AS cache_hit_ratio
        FROM pg_stat_database WHERE datname = current_database()
    """)


def statements_totals() -> dict[str, Any] | None:
    if not pg_stat_statements_available():
        return None
    return _one("""
        SELECT sum(calls)::bigint AS calls, sum(total_exec_time) AS total_exec_ms
        FROM pg_stat_statements s JOIN pg_database d ON d.oid = s.dbid
        WHERE d.datname = current_database()
    """)


def running_queries(min_duration_s: float = 0.0, limit: int = 100) -> list[dict[str, Any]]:
    rows = _rows("""
        SELECT pid, usename, application_name, client_addr::text AS client_addr, state,
               wait_event_type, wait_event, backend_type,
               query_id::text AS query_id, query, query_start, xact_start,
               extract(epoch FROM now() - query_start) AS duration_s,
               extract(epoch FROM now() - xact_start) AS xact_duration_s,
               cardinality(pg_blocking_pids(pid)) AS blocked_by_count
        FROM pg_stat_activity
        WHERE backend_type = 'client backend' AND pid <> pg_backend_pid()
          AND state IS NOT NULL AND state <> 'idle'
          AND (query_start IS NULL OR extract(epoch FROM now() - query_start) >= :min_d)
        ORDER BY query_start NULLS LAST LIMIT :lim
    """, {"min_d": min_duration_s, "lim": limit})
    for r in rows:
        r["query"] = mask_sql(r["query"])
        r["duration_s"] = round(float(r["duration_s"]), 3) if r["duration_s"] is not None else None
        r["xact_duration_s"] = (round(float(r["xact_duration_s"]), 3)
                                if r["xact_duration_s"] is not None else None)
    return rows


def lock_info() -> dict[str, Any]:
    blocked = _rows("""
        SELECT a.pid AS blocked_pid, a.application_name AS blocked_app,
               a.wait_event_type, a.wait_event,
               extract(epoch FROM now() - a.query_start) AS waiting_s,
               a.query AS blocked_query, pg_blocking_pids(a.pid) AS blocking_pids
        FROM pg_stat_activity a
        WHERE cardinality(pg_blocking_pids(a.pid)) > 0
        ORDER BY waiting_s DESC NULLS LAST LIMIT 50
    """)
    blocking_pids = sorted({p for r in blocked for p in (r["blocking_pids"] or [])})
    blocking = []
    if blocking_pids:
        blocking = _rows("""
            SELECT pid, application_name, state, query,
                   extract(epoch FROM now() - xact_start) AS xact_duration_s
            FROM pg_stat_activity WHERE pid = ANY(:pids)
        """, {"pids": blocking_pids})
    for r in blocked:
        r["blocked_query"] = mask_sql(r["blocked_query"])
        r["waiting_s"] = round(float(r["waiting_s"] or 0), 3)
    for r in blocking:
        r["query"] = mask_sql(r["query"])
        r["xact_duration_s"] = round(float(r["xact_duration_s"] or 0), 3)
    modes = _rows("""
        SELECT mode, granted, count(*) AS locks FROM pg_locks
        WHERE database = (SELECT oid FROM pg_database WHERE datname = current_database())
        GROUP BY mode, granted ORDER BY locks DESC
    """)
    wait_events = _rows("""
        SELECT wait_event_type, wait_event, count(*) AS sessions
        FROM pg_stat_activity
        WHERE backend_type = 'client backend' AND wait_event IS NOT NULL AND state <> 'idle'
        GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20
    """)
    return {"lock_waits": len(blocked), "blocked_sessions": blocked, "blocking_sessions": blocking,
            "lock_modes": modes, "wait_events": wait_events}


def top_statements(limit: int = 20, order: str = "mean") -> list[dict[str, Any]]:
    if not pg_stat_statements_available():
        return []
    order_col = {"mean": "mean_exec_time", "total": "total_exec_time", "calls": "calls"}.get(order,
                                                                                         "mean_exec_time")
    rows = _rows(f"""
        SELECT queryid::text AS query_id, calls, total_exec_time AS total_ms,
               mean_exec_time AS mean_ms, max_exec_time AS max_ms, rows,
               shared_blks_hit, shared_blks_read, temp_blks_written, query
        FROM pg_stat_statements s JOIN pg_database d ON d.oid = s.dbid
        WHERE d.datname = current_database() AND calls > 0
          AND query NOT ILIKE '%pg_stat_%' AND query NOT ILIKE 'EXPLAIN%'
        ORDER BY {order_col} DESC LIMIT :lim
    """, {"lim": limit})
    for r in rows:
        r["query"] = mask_sql(r["query"])
        for k in ("total_ms", "mean_ms", "max_ms"):
            r[k] = round(float(r[k]), 3)
    return rows


def table_stats() -> list[dict[str, Any]]:
    return _rows("""
        SELECT relname AS table_name, n_live_tup AS live_rows, seq_scan, idx_scan,
               n_tup_ins, n_tup_upd, n_tup_del,
               pg_total_relation_size(relid) AS total_bytes
        FROM pg_stat_user_tables ORDER BY total_bytes DESC LIMIT 20
    """)


def index_info(table: str | None = None) -> list[dict[str, Any]]:
    return _rows("""
        SELECT s.relname AS table_name, s.indexrelname AS index_name, s.idx_scan,
               pg_relation_size(s.indexrelid) AS size_bytes, i.indexdef
        FROM pg_stat_user_indexes s JOIN pg_indexes i
          ON i.indexname = s.indexrelname AND i.schemaname = s.schemaname
        WHERE (CAST(:t AS text) IS NULL OR s.relname = CAST(:t AS text))
        ORDER BY s.relname, s.indexrelname
    """, {"t": table})
