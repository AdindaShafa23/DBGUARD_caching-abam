"""Guarded query intervention (P2).

Only sessions opened by DBGuard simulations (application_name 'dbguard-sim-*'), owned by the
application role, connected to the lab database, and not belonging to the API/agent/monitor can be
targeted. Dry-run is the default; real execution additionally requires INTERVENTION_ENABLED=true and
an explicit confirmation string. Every request (dry-run or not) is logged in intervention_logs.

pg_cancel_backend(pid)    -> cancels the session's current query; the session stays connected.
pg_terminate_backend(pid) -> terminates the whole session (connection closed, transaction rolled back).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.core.config import get_settings
from app.database.session import engine, session_scope
from app.models import InterventionLog
from app.services.masking import mask_sql

settings = get_settings()
ALLOW_PREFIX = "dbguard-sim-"
DENY_APPS = ("dbguard-api", "dbguard-agent", "dbguard-monitor", "psql", "pgAdmin", "postgres_exporter")


def _session(pid: int) -> dict[str, Any] | None:
    with engine.connect() as c:
        r = c.execute(text("""
            SELECT pid, usename, datname, application_name, backend_type, state, query,
                   extract(epoch FROM now() - query_start) AS duration_s,
                   pid = pg_backend_pid() AS is_self, current_user AS me
            FROM pg_stat_activity WHERE pid = :pid
        """), {"pid": pid}).mappings().first()
        return dict(r) if r else None


def checks_for(pid: int) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    s = _session(pid)
    if s is None:
        return [{"check": "session exists", "ok": False, "detail": f"pid {pid} not found"}], None
    app = s["application_name"] or ""
    checks = [
        {"check": "session exists", "ok": True, "detail": f"pid {pid}"},
        {"check": "client backend (not a system process)", "ok": s["backend_type"] == "client backend",
         "detail": s["backend_type"]},
        {"check": "connected to the lab database", "ok": s["datname"] == settings.db_name, "detail": s["datname"]},
        {"check": "owned by the application role", "ok": s["usename"] == s["me"], "detail": s["usename"]},
        {"check": f"allow-listed application ({ALLOW_PREFIX}*)", "ok": app.startswith(ALLOW_PREFIX),
         "detail": app or "(none)"},
        {"check": "not a DBGuard API/agent/monitor/admin session",
         "ok": not any(app.startswith(d) for d in DENY_APPS) and not s["is_self"], "detail": app or "(none)"},
    ]
    return checks, s


def request(pid: int, action: str, dry_run: bool = True, confirm: str | None = None,
            requested_by: str = "dashboard") -> dict[str, Any]:
    if action not in ("cancel", "terminate"):
        raise ValueError("action must be 'cancel' or 'terminate'")
    checks, s = checks_for(pid)
    eligible = all(c["ok"] for c in checks)
    executed, result = False, ""
    if not eligible:
        result = "Refused: session failed safety checks"
    elif dry_run:
        result = f"Dry run: pg_{action}_backend({pid}) would be executed"
    elif not settings.intervention_enabled:
        result = "Refused: INTERVENTION_ENABLED is false (dry-run only)"
    elif confirm != f"{action} {pid}":
        result = f"Refused: confirmation text must be exactly '{action} {pid}'"
    else:
        fn = "pg_cancel_backend" if action == "cancel" else "pg_terminate_backend"
        with engine.connect() as c:
            ok = c.execute(text(f"SELECT {fn}(:pid)"), {"pid": pid}).scalar_one()
            c.commit()
        executed = bool(ok)
        result = f"{fn}({pid}) returned {ok}"
    with session_scope() as db:
        row = InterventionLog(pid=pid, action=action, dry_run=dry_run, executed=executed, result=result,
                              checks=checks, requested_by=requested_by,
                              query_text=mask_sql(s["query"]) if s else None)
        db.add(row)
        db.flush()
        log_id = row.id
    return {"id": log_id, "pid": pid, "action": action, "dry_run": dry_run, "eligible": eligible,
            "executed": executed, "result": result, "checks": checks,
            "intervention_enabled": settings.intervention_enabled}
