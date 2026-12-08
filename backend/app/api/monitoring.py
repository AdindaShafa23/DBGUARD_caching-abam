"""Live monitoring endpoints (real PostgreSQL statistics + Prometheus integration)."""
from __future__ import annotations

import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.models import SlowQueryLog
from app.monitoring import collector
from app.services.settings_service import get_thresholds

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])
settings = get_settings()

METRIC_SOURCES = {
    "connections (total/active/idle/idle in transaction/waiting)": "pg_stat_activity (SQL collector) + "
    "pg_stat_activity_count (postgres_exporter → Prometheus)",
    "max_connections": "pg_settings",
    "transactions committed / rolled back, TPS, error rate": "pg_stat_database xact_commit/xact_rollback "
    "(deltas computed by the API sampler)",
    "cache hit ratio, block reads/hits": "pg_stat_database blks_hit/blks_read",
    "deadlocks, temp files/bytes": "pg_stat_database",
    "running / slow queries, wait events": "pg_stat_activity (literals masked)",
    "lock waits, blocked/blocking sessions": "pg_stat_activity + pg_blocking_pids() + pg_locks",
    "average query duration, top statements": "pg_stat_statements (if the extension is installed)",
    "database size, uptime": "pg_database_size(), pg_postmaster_start_time()",
    "simulation throughput/latency": "DBGuard API /metrics (prometheus_client) → Prometheus",
}


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"Database statistics unavailable: "
                                                    f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}")


@router.get("/connections")
def connections():
    data = _guard(collector.connection_stats)
    thr = get_thresholds()
    data["thresholds"] = {"warning_pct": thr["connection_warning_pct"], "critical_pct": thr["connection_critical_pct"]}
    return data


@router.get("/queries")
def queries(db: Session = Depends(get_db), limit: int = Query(100, ge=1, le=500)):
    thr = get_thresholds()
    running = _guard(collector.running_queries, 0.0, limit)
    recent = db.execute(select(SlowQueryLog).order_by(SlowQueryLog.detected_at.desc()).limit(50)).scalars().all()
    return {
        "thresholds": {"warning_s": thr["slow_query_warning_s"], "critical_s": thr["slow_query_critical_s"]},
        "running": running,
        "slow": [q for q in running if q["state"] == "active" and (q["duration_s"] or 0) >= thr["slow_query_warning_s"]],
        "states": {s: sum(1 for q in running if q["state"] == s) for s in {q["state"] for q in running}},
        "pg_stat_statements_available": collector.pg_stat_statements_available(),
        "top_statements": _guard(collector.top_statements, 15, "mean"),
        "recent_slow_log": [{c.name: getattr(r, c.name) for c in SlowQueryLog.__table__.columns} for r in recent],
    }


@router.get("/locks")
def locks():
    return _guard(collector.lock_info)


@router.get("/database")
def database():
    info = _guard(collector.database_info)
    counters = _guard(collector.database_counters)
    return {"info": info, "counters": counters, "tables": _guard(collector.table_stats),
            "pg_stat_statements_available": collector.pg_stat_statements_available(),
            "metric_sources": METRIC_SOURCES}


# ---------------------------------------------------------------- Prometheus integration
PROM_SERIES = {
    "exporter_connections": ('sum by (state) (pg_stat_activity_count{datname="%s"})', "Connections by state (exporter)"),
    "exporter_tps": ('sum(rate(pg_stat_database_xact_commit{datname="%s"}[1m]) + '
                     'rate(pg_stat_database_xact_rollback{datname="%s"}[1m]))', "TPS (exporter)"),
    "exporter_cache_hit": ('100 * sum(rate(pg_stat_database_blks_hit{datname="%s"}[1m])) / '
                           'clamp_min(sum(rate(pg_stat_database_blks_hit{datname="%s"}[1m])) + '
                           'sum(rate(pg_stat_database_blks_read{datname="%s"}[1m])), 1)', "Cache hit % (1m)"),
    "sim_ops_rate": ("sum by (scenario) (rate(dbguard_simulation_operations_total[30s]))", "Simulation ops/s"),
    "sim_latency_p95": ("histogram_quantile(0.95, sum by (le, scenario) "
                        "(rate(dbguard_simulation_operation_seconds_bucket[30s]))) * 1000", "Simulation p95 (ms)"),
}


@router.get("/prometheus")
def prometheus_status():
    out = {"url": settings.prometheus_public_url, "grafana_url": settings.grafana_public_url,
           "reachable": False, "targets": []}
    try:
        r = httpx.get(f"{settings.prometheus_url}/api/v1/targets", timeout=3)
        r.raise_for_status()
        out["reachable"] = True
        for t in r.json()["data"]["activeTargets"]:
            out["targets"].append({"job": t["labels"].get("job"), "instance": t["labels"].get("instance"),
                                   "health": t["health"], "last_scrape": t.get("lastScrape"),
                                   "last_error": t.get("lastError") or None,
                                   "scrape_duration_ms": round(t.get("lastScrapeDuration", 0) * 1000, 1)})
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return out


@router.get("/prometheus/series")
def prometheus_series(key: str, minutes: int = Query(15, ge=1, le=360)):
    if key not in PROM_SERIES:
        raise HTTPException(422, f"key must be one of {sorted(PROM_SERIES)}")
    tmpl, title = PROM_SERIES[key]
    q = tmpl.replace("%s", settings.db_name)
    end = time.time()
    step = max(5, int(minutes * 60 / 180))
    try:
        r = httpx.get(f"{settings.prometheus_url}/api/v1/query_range",
                      params={"query": q, "start": end - minutes * 60, "end": end, "step": step}, timeout=5)
        r.raise_for_status()
        body = r.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"Prometheus unavailable: {type(exc).__name__}: {str(exc)[:160]}") from exc
    series = []
    for s in body["data"]["result"]:
        label = ",".join(f"{k}={v}" for k, v in s["metric"].items()) or "value"
        series.append({"label": label, "points": [{"ts": float(t), "v": (float(v) if v not in ("NaN", "+Inf", "-Inf") else None)}
                                                  for t, v in s["values"]]})
    return {"key": key, "title": title, "query": q, "step_s": step, "series": series}
