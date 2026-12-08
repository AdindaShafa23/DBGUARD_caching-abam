"""Health and overview dashboard endpoints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.models import AgentStatus, Alert, MetricSnapshot
from app.monitoring import collector, health
from app.monitoring import metrics as pm
from app.monitoring.sampler import sampler
from app.services.settings_service import get_thresholds

router = APIRouter(tags=["dashboard"])
settings = get_settings()


def agent_summary(db: Session) -> dict:
    row = db.get(AgentStatus, 1)
    if row is None:
        return {"process_alive": False, "enabled": None, "state": "not_started"}
    thr = get_thresholds()
    age = ((datetime.now(timezone.utc) - row.last_heartbeat_at).total_seconds()
           if row.last_heartbeat_at else None)
    alive = age is not None and age < max(30, 3 * thr["monitoring_interval_s"])
    return {"process_alive": alive, "enabled": row.enabled, "state": row.state if alive else "offline",
            "heartbeat_age_s": round(age, 1) if age is not None else None}


@router.get("/api/health/live")
def live():
    return {"status": "ok"}


@router.get("/api/health")
def health_check(db: Session = Depends(get_db)):
    up, ms, err = collector.ping()
    prom = {"reachable": False}
    try:
        r = httpx.get(f"{settings.prometheus_url}/-/ready", timeout=1.5)
        prom = {"reachable": r.status_code == 200}
    except Exception as exc:  # noqa: BLE001
        prom = {"reachable": False, "error": type(exc).__name__}
    try:
        agent = agent_summary(db)
    except Exception:  # noqa: BLE001
        agent = {"process_alive": None, "state": "unknown"}
    body = {"status": "ok" if up else "degraded", "time": datetime.now(timezone.utc),
            "environment": settings.environment_name, "api": "up",
            "database": {"up": up, "latency_ms": ms, "error": err, "name": settings.db_name},
            "sampler": {"last_sample_at": sampler.latest_at, "error": sampler.last_error},
            "agent": agent, "prometheus": prom,
            "pg_stat_statements": collector.pg_stat_statements_available() if up else None}
    return JSONResponse(content=_jsonable(body), status_code=200 if up else 503)


def _jsonable(o):
    from fastapi.encoders import jsonable_encoder
    return jsonable_encoder(o)


def _kpi(name, value, unit, status, description, trend=None):
    return {"name": name, "value": value, "unit": unit, "status": status, "description": description,
            "trend": trend or []}


@router.get("/api/dashboard/overview")
def overview(db: Session = Depends(get_db)):
    thr = get_thresholds()
    snap, at = sampler.latest, sampler.latest_at
    # Everything read from the database below is optional: when PostgreSQL is down the overview
    # still answers from the sampler's in-memory snapshot (status DOWN / CRITICAL), never a 503.
    db_ok = bool(snap and snap.get("db_up"))
    new_dl = 0
    recent: list = []
    alerts: list = []
    agent = {"process_alive": None, "enabled": None, "state": "unknown"}
    if db_ok:
        try:
            prev = db.execute(select(MetricSnapshot.deadlocks_total).where(
                MetricSnapshot.ts <= datetime.now(timezone.utc) - timedelta(seconds=60),
                MetricSnapshot.deadlocks_total.isnot(None)).order_by(MetricSnapshot.ts.desc()).limit(1)
            ).scalar_one_or_none()
            if prev is not None and snap.get("deadlocks_total") is not None:
                new_dl = max(0, snap["deadlocks_total"] - prev)
            recent = db.execute(select(MetricSnapshot).where(
                MetricSnapshot.ts >= datetime.now(timezone.utc) - timedelta(minutes=10)).order_by(MetricSnapshot.ts)
            ).scalars().all()
            alerts = db.execute(select(Alert).where(Alert.resolved_at.is_(None)).order_by(
                Alert.created_at.desc()).limit(6)).scalars().all()
            agent = agent_summary(db)
        except Exception:  # noqa: BLE001
            db.rollback()
    h = health.evaluate(snap, at, thr, new_dl)
    pm.HEALTH.set(health.STATE_CODE[h["status"]])

    def tr(attr):
        return [{"ts": s.ts, "v": getattr(s, attr)} for s in recent if getattr(s, attr) is not None]

    unknown = h["status"] == "UNKNOWN"
    up = bool(snap and snap.get("db_up")) and not unknown
    mc = snap.get("max_connections") if up else None
    total = snap.get("total_connections") if up else None
    util = round(100.0 * total / mc, 1) if up and mc else None

    def lvl(v, warn, crit, higher_is_bad=True):
        if v is None:
            return "UNKNOWN"
        if higher_is_bad:
            return "CRITICAL" if v >= crit else "WARNING" if v >= warn else "HEALTHY"
        return "CRITICAL" if v < crit else "WARNING" if v < warn else "HEALTHY"

    g = (lambda k: snap.get(k)) if up else (lambda k: None)
    kpis = [
        _kpi("Database Status", "UP" if up else ("UNKNOWN" if unknown else "DOWN"), "",
             "HEALTHY" if up else ("UNKNOWN" if unknown else "CRITICAL"),
             "Result of SELECT 1 from the monitoring connection",
             [{"ts": s.ts, "v": 1 if s.db_up else 0} for s in recent]),
        _kpi("Active Connections", g("active_connections"), "sessions",
             "HEALTHY" if up else "UNKNOWN", "Client sessions currently executing (pg_stat_activity)",
             tr("active_connections")),
        _kpi("Maximum Connections", mc, "slots", "HEALTHY" if up else "UNKNOWN",
             "max_connections server setting (pg_settings)"),
        _kpi("Connection Utilization", util, "%",
             lvl(util, thr["connection_warning_pct"], thr["connection_critical_pct"]),
             f"All client connections ({total}) / max_connections" if up else "Unavailable",
             [{"ts": s.ts, "v": round(100.0 * s.total_connections / s.max_connections, 1)}
              for s in recent if s.total_connections is not None and s.max_connections]),
        _kpi("Slow Queries", g("slow_queries"), "active",
             "UNKNOWN" if not up else ("WARNING" if (g("slow_queries") or 0) > 0 else "HEALTHY"),
             f"Active queries running ≥ {thr['slow_query_warning_s']}s", tr("slow_queries")),
        _kpi("Transactions / sec", g("tps"), "tps", "HEALTHY" if up and g("tps") is not None else "UNKNOWN",
             "Δ(xact_commit + xact_rollback) / Δt (pg_stat_database)", tr("tps")),
        _kpi("Cache Hit Ratio", g("cache_hit_ratio"), "%",
             lvl(g("cache_hit_ratio"), thr["cache_hit_warning_pct"], thr["cache_hit_warning_pct"] - 10, False),
             "blks_hit / (blks_hit + blks_read) since stats reset", tr("cache_hit_ratio")),
        _kpi("Avg Query Duration", g("avg_query_ms"), "ms",
             "UNKNOWN" if g("avg_query_ms") is None else
             lvl(g("avg_query_ms"), thr["slow_query_warning_s"] * 1000 / 4, thr["slow_query_warning_s"] * 1000),
             "Δtotal_exec_time / Δcalls over the last sample (pg_stat_statements)"
             if not up or collector.pg_stat_statements_available() else "pg_stat_statements not available",
             tr("avg_query_ms")),
    ]
    return {
        "health": h, "last_updated": at, "sampler_error": sampler.last_error,
        "kpis": kpis, "database": settings.db_name, "environment": settings.environment_name,
        "probe_latency_ms": snap.get("probe_ms") if snap else None,
        "recent_alerts": [{"id": a.id, "severity": a.severity, "title": a.title, "created_at": a.created_at,
                           "acknowledged": a.acknowledged} for a in alerts],
        "agent": agent,
    }


HISTORY_FIELDS = ["total_connections", "active_connections", "idle_connections", "idle_in_tx",
                  "waiting_sessions", "max_connections", "tps", "commits_per_sec", "rollbacks_per_sec",
                  "error_rate_pct", "cache_hit_ratio", "avg_query_ms", "slow_queries", "longest_query_s",
                  "lock_waits"]


@router.get("/api/dashboard/history")
def history(minutes: int = Query(30, ge=1, le=1440), db: Session = Depends(get_db)):
    bucket_s = max(settings.sampler_interval, int(minutes * 60 / 360))
    aggs = ", ".join(
        f"{'max' if f in ('max_connections', 'slow_queries', 'longest_query_s', 'lock_waits') else 'avg'}({f}) AS {f}"
        for f in HISTORY_FIELDS)
    rows = db.execute(text(f"""
        SELECT date_bin(make_interval(secs => :b), ts, TIMESTAMPTZ '2000-01-01') AS ts,
               bool_and(db_up) AS db_up, {aggs}
        FROM metric_snapshots WHERE ts >= now() - make_interval(mins => :m)
        GROUP BY 1 ORDER BY 1
    """), {"b": bucket_s, "m": minutes}).mappings().all()
    points = []
    for r in rows:
        p = {"ts": r["ts"], "db_up": r["db_up"]}
        for f in HISTORY_FIELDS:
            v = r[f]
            p[f] = round(float(v), 3) if v is not None else None
        p["connection_utilization"] = (round(100 * p["total_connections"] / p["max_connections"], 2)
                                       if p["total_connections"] is not None and p["max_connections"] else None)
        points.append(p)
    return {"minutes": minutes, "bucket_s": bucket_s, "points": points}
