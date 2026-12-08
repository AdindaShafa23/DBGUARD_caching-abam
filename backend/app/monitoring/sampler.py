"""Background sampler: periodically snapshots real PostgreSQL statistics.

Runs in a daemon thread inside the API process (one cheap round of catalog queries every
SAMPLER_INTERVAL seconds). Rates (TPS, rollback %, mean query time) are computed from deltas of
cumulative counters between consecutive samples. Snapshots feed the dashboard history and the
health evaluation; nothing here is synthetic.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select

from app.core.config import get_settings
from app.core.logging import log_event
from app.database.session import session_scope
from app.models import Alert, MetricSnapshot
from app.monitoring import collector
from app.monitoring import metrics as pm
from app.services.settings_service import get_thresholds

log = logging.getLogger("dbguard.sampler")
settings = get_settings()

RETENTION = timedelta(hours=24)


class Sampler:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._prev: dict[str, Any] | None = None
        self.latest: dict[str, Any] | None = None
        self.latest_at: datetime | None = None
        self.last_error: str | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="dbguard-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        n = 0
        while not self._stop.is_set():
            t0 = time.monotonic()
            self.sample_once()
            n += 1
            if n % 120 == 0:
                self._prune()
            self._stop.wait(max(0.5, settings.sampler_interval - (time.monotonic() - t0)))

    def sample_once(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        thr = get_thresholds()
        snap: dict[str, Any] = {"ts": now, "db_up": False}
        up, probe_ms, err = collector.ping()
        pm.DB_UP.set(1 if up else 0)
        if probe_ms is not None:
            pm.DB_PROBE_MS.set(probe_ms)
        snap["probe_ms"] = probe_ms
        if up:
            try:
                conn = collector.connection_stats()
                ctr = collector.database_counters()
                stm = collector.statements_totals()
                running = collector.running_queries(min_duration_s=0.0, limit=500)
                slow = [r for r in running if r["state"] == "active"
                        and (r["duration_s"] or 0) >= thr["slow_query_warning_s"]]
                longest = max((r["duration_s"] or 0 for r in running if r["state"] == "active"),
                              default=0.0)
                lock_waits = sum(1 for r in running if (r["blocked_by_count"] or 0) > 0)
                snap.update({
                    "db_up": True,
                    "total_connections": conn["total"], "active_connections": conn["active"],
                    "idle_connections": conn["idle"], "idle_in_tx": conn["idle_in_transaction"],
                    "waiting_sessions": conn["waiting"], "max_connections": conn["max_connections"],
                    "cache_hit_ratio": float(ctr["cache_hit_ratio"]) if ctr.get("cache_hit_ratio") is not None else None,
                    "slow_queries": len(slow), "longest_query_s": round(longest, 3),
                    "deadlocks_total": ctr["deadlocks"], "lock_waits": lock_waits,
                    "temp_bytes_total": ctr["temp_bytes"],
                    "_commit": ctr["xact_commit"], "_rollback": ctr["xact_rollback"],
                    "_blks_hit": ctr["blks_hit"], "_blks_read": ctr["blks_read"],
                    "_calls": stm["calls"] if stm else None,
                    "_exec_ms": float(stm["total_exec_ms"]) if stm and stm["total_exec_ms"] is not None else None,
                    "_mono": time.monotonic(),
                })
                self._derive_rates(snap)
                pm.DB_SLOW_QUERIES.set(len(slow))
                if snap.get("avg_query_ms") is not None:
                    pm.DB_AVG_QUERY_MS.set(snap["avg_query_ms"])
                self.last_error = None
            except Exception as exc:  # noqa: BLE001
                snap["db_up"] = False
                err = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        if err:
            self.last_error = err
            snap["error"] = err
            log_event(log, "sample failed", logging.WARNING, error=err)
        self._persist(snap)
        with self._lock:
            self.latest, self.latest_at = snap, now
        return snap

    def _derive_rates(self, snap: dict[str, Any]) -> None:
        prev = self._prev
        self._prev = snap
        if not prev or not prev.get("db_up"):
            return
        dt = snap["_mono"] - prev["_mono"]
        if dt <= 0:
            return
        dc = snap["_commit"] - prev["_commit"]
        dr = snap["_rollback"] - prev["_rollback"]
        if dc < 0 or dr < 0:  # stats reset
            return
        snap["commits_per_sec"] = round(dc / dt, 2)
        snap["rollbacks_per_sec"] = round(dr / dt, 2)
        snap["tps"] = round((dc + dr) / dt, 2)
        snap["error_rate_pct"] = round(100.0 * dr / (dc + dr), 3) if dc + dr > 0 else 0.0
        if snap.get("_calls") is not None and prev.get("_calls") is not None:
            dcalls = snap["_calls"] - prev["_calls"]
            dms = snap["_exec_ms"] - prev["_exec_ms"]
            if dcalls > 0 and dms >= 0:
                snap["avg_query_ms"] = round(dms / dcalls, 3)
            elif dcalls == 0:
                snap["avg_query_ms"] = 0.0

    def _persist(self, snap: dict[str, Any]) -> None:
        cols = {c.name for c in MetricSnapshot.__table__.columns} - {"id"}
        try:
            with session_scope() as db:
                db.add(MetricSnapshot(**{k: v for k, v in snap.items() if k in cols}))
                for sev in ("INFO", "WARNING", "CRITICAL"):
                    n = db.execute(select(func.count()).select_from(Alert).where(
                        Alert.severity == sev, Alert.resolved_at.is_(None),
                        Alert.acknowledged.is_(False))).scalar_one()
                    pm.ALERTS_OPEN.labels(sev).set(n)
        except Exception as exc:  # noqa: BLE001 - DB down: keep in memory only
            log_event(log, "snapshot not persisted", logging.DEBUG, error=str(exc)[:200])

    def _prune(self) -> None:
        try:
            with session_scope() as db:
                db.execute(delete(MetricSnapshot).where(
                    MetricSnapshot.ts < datetime.now(timezone.utc) - RETENTION))
        except Exception:  # noqa: BLE001
            pass


sampler = Sampler()
