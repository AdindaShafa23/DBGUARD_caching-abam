"""Automated monitoring agent.

Each cycle reads real PostgreSQL statistics, evaluates them against the configurable thresholds,
stores slow-query logs and alerts (deduplicated by key, auto-resolved when the condition clears),
and sends e-mail for WARNING/CRITICAL alerts with a per-key cooldown.

It runs as its own process (``python -m app.agent.runner``, the ``monitoring_agent`` service) so it
never blocks the API, or optionally embedded in a daemon thread (AGENT_EMBEDDED=true).
Start/stop is controlled through agent_status.enabled, which the API toggles.
"""
from __future__ import annotations

import hashlib
import logging
import os
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.agent.notifier import email_configured, send_alert_email
from app.core.config import get_settings
from app.core.logging import log_event
from app.database.session import session_scope
from app.models import AgentStatus, Alert, SlowQueryLog
from app.monitoring import collector
from app.services.incident_report import tracker as incident_tracker
from app.services.settings_service import get_thresholds

log = logging.getLogger("dbguard.agent")
settings = get_settings()
SEV_RANK = {"INFO": 0, "WARNING": 1, "CRITICAL": 2}
AUTO_RESOLVE_PREFIXES = ("db_availability", "connection_utilization", "slow_query:", "idle_tx:",
                         "lock_wait", "deadlocks", "cache_hit")


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Finding:
    key: str
    severity: str
    metric: str
    observed: float | None
    threshold: float | None
    unit: str
    title: str
    description: str
    action: str
    query_id: str | None = None
    pid: int | None = None
    details: dict[str, Any] = field(default_factory=dict)


class MonitoringAgent:
    def __init__(self) -> None:
        self.instance = f"{socket.gethostname()}:{os.getpid()}"
        self.prev_counters: dict[str, Any] | None = None
        self.last_sent: dict[str, float] = {}
        self.pending: list[Finding] = []      # findings raised while the DB was unreachable
        self.db_was_down = False
        self._stop = threading.Event()

    # ------------------------------------------------------------- checks
    def collect(self) -> list[Finding]:
        thr = get_thresholds()
        db = settings.db_name
        up, probe_ms, err = collector.ping()
        if not up:
            return [Finding("db_availability", "CRITICAL", "database_availability", 0, 1, "",
                            f"Database {db} is unreachable",
                            f"The agent could not open a connection: {err}",
                            "Check that PostgreSQL is running and accepting connections "
                            "(pg_isready), review the server log, and verify max_connections is not "
                            "exhausted by runaway sessions.")]
        f: list[Finding] = []
        conn = collector.connection_stats()
        util = conn["utilization_pct"] or 0
        if util >= thr["connection_warning_pct"]:
            sev = "CRITICAL" if util >= thr["connection_critical_pct"] else "WARNING"
            top = conn["by_application"][:3]
            f.append(Finding(
                "connection_utilization", sev, "connection_utilization", round(util, 1),
                thr["connection_critical_pct"] if sev == "CRITICAL" else thr["connection_warning_pct"], "%",
                f"Connection utilization {util:.0f}% ({conn['total']}/{conn['max_connections']})",
                "Client connections are approaching max_connections. Top consumers: "
                + ", ".join(f"{a['application_name']} ({a['connections']})" for a in top),
                "Put a connection pooler (e.g. PgBouncer) in front of the database, cap application pool "
                "sizes, and close idle sessions. Stop the connection-pressure simulation if running.",
                details={"by_application": top, "active": conn["active"], "idle": conn["idle"]}))

        running = collector.running_queries(0.0, limit=500)
        groups: dict[str, list[dict[str, Any]]] = {}
        for q in running:
            dur = q["duration_s"] or 0
            if q["state"] == "active" and dur >= thr["slow_query_warning_s"]:
                sev = "CRITICAL" if dur >= thr["slow_query_critical_s"] else "WARNING"
                self._log_slow_query(q, sev)        # every instance is logged individually
                pattern = q["query_id"] or hashlib.md5(q["query"].encode()).hexdigest()[:16]
                groups.setdefault(pattern, []).append(q)
            elif (q["state"] or "").startswith("idle in transaction") and \
                    (q["xact_duration_s"] or 0) >= thr["slow_query_critical_s"]:
                f.append(Finding(
                    f"idle_tx:{q['pid']}", "WARNING", "idle_in_transaction", q["xact_duration_s"],
                    thr["slow_query_critical_s"], "s",
                    f"Session {q['pid']} idle in transaction for {q['xact_duration_s']:.0f}s",
                    "An open transaction holds snapshots and possibly locks while doing nothing.",
                    "Fix the application to commit/rollback promptly; set "
                    "idle_in_transaction_session_timeout as a safety net.",
                    pid=q["pid"], details={"application_name": q["application_name"]}))
        # One alert per query pattern (deduplicated), not per session.
        for pattern, qs in groups.items():
            worst = max(qs, key=lambda x: x["duration_s"] or 0)
            dur = worst["duration_s"] or 0
            sev = "CRITICAL" if dur >= thr["slow_query_critical_s"] else "WARNING"
            waits = sorted({f"{x['wait_event_type']}/{x['wait_event']}" for x in qs if x["wait_event_type"]})
            apps = sorted({x["application_name"] or "unknown" for x in qs})
            f.append(Finding(
                f"slow_query:{pattern}", sev, "query_duration", round(dur, 2),
                thr["slow_query_critical_s"] if sev == "CRITICAL" else thr["slow_query_warning_s"], "s",
                f"{len(qs)} slow session(s) running the same query (max {dur:.1f}s)",
                f"Query: {worst['query'][:260]} | Sessions: {len(qs)} (pids {[x['pid'] for x in qs][:8]}) | "
                f"Apps: {', '.join(apps)[:120]} | Waits: {', '.join(waits) or 'none (on CPU/IO)'}",
                "Open the Query Analyzer and EXPLAIN this query pattern; look for sequential scans on large "
                "tables or disk sorts. If sessions wait on Lock events, find the blocker under Live "
                "Monitoring → Locks. A runaway lab session can be cancelled with pg_cancel_backend via the "
                "guarded intervention panel (dry-run first).",
                query_id=worst["query_id"], pid=worst["pid"],
                details={"pids": [x["pid"] for x in qs][:50], "sessions": len(qs), "applications": apps,
                         "wait_events": waits}))

        locks = collector.lock_info()
        waits = [b for b in locks["blocked_sessions"] if b["waiting_s"] >= thr["lock_wait_warning_s"]]
        if waits:
            worst = max(b["waiting_s"] for b in waits)
            sev = "CRITICAL" if worst >= 3 * thr["lock_wait_warning_s"] else "WARNING"
            blockers = sorted({p for b in waits for p in b["blocking_pids"]})
            f.append(Finding(
                "lock_wait", sev, "lock_wait", round(worst, 1), thr["lock_wait_warning_s"], "s",
                f"{len(waits)} session(s) blocked by locks (longest {worst:.1f}s)",
                f"Blocking pid(s): {blockers}. Example blocked query: {waits[0]['blocked_query'][:200]}",
                "Identify the blocking transaction in Live Monitoring → Locks; shorten transactions that "
                "update hot rows, and cancel the blocker if it is a runaway lab session.",
                details={"blocking_pids": blockers, "blocked": len(waits)}))

        ctr = collector.database_counters()
        prev = self.prev_counters
        self.prev_counters = ctr
        if prev:
            dd = ctr["deadlocks"] - prev["deadlocks"]
            if dd > 0:
                f.append(Finding("deadlocks", "CRITICAL", "deadlocks", dd, 0, "",
                                 f"{dd} deadlock(s) detected",
                                 "PostgreSQL aborted transactions to resolve a lock cycle.",
                                 "Access rows in a consistent order in all transactions and keep "
                                 "transactions short. Check the server log for the involved statements."))
            dh, dr = ctr["blks_hit"] - prev["blks_hit"], ctr["blks_read"] - prev["blks_read"]
            if dh >= 0 and dr >= 0 and dh + dr > 5000:
                ratio = 100.0 * dh / (dh + dr)
                if ratio < thr["cache_hit_warning_pct"]:
                    f.append(Finding("cache_hit", "WARNING", "cache_hit_ratio", round(ratio, 2),
                                     thr["cache_hit_warning_pct"], "%",
                                     f"Cache hit ratio dropped to {ratio:.1f}%",
                                     f"{dr:,} blocks were read from disk in the last interval.",
                                     "Large scans are evicting the working set. Index selective queries, "
                                     "schedule heavy reports off-peak, or increase shared_buffers."))

        for s in collector.top_statements(limit=5, order="mean"):
            if s["mean_ms"] >= thr["slow_query_warning_s"] * 1000 and s["calls"] >= 1:
                f.append(Finding(
                    f"stmt:{s['query_id']}", "INFO", "statement_mean_time", round(s["mean_ms"], 1),
                    thr["slow_query_warning_s"] * 1000, "ms",
                    f"Statement with mean time {s['mean_ms']:.0f} ms (pg_stat_statements)",
                    f"{s['calls']} call(s), max {s['max_ms']:.0f} ms. Query: {s['query'][:240]}",
                    "Review this statement in the Query Analyzer; consider indexing, pre-aggregation or "
                    "moving it off the critical path.", query_id=s["query_id"]))
        return f

    def _log_slow_query(self, q: dict[str, Any], sev: str) -> None:
        from sqlalchemy.dialects.postgresql import insert
        with session_scope() as db:
            stmt = insert(SlowQueryLog).values(
                pid=q["pid"], query_start=q["query_start"], query_id=q["query_id"], query_text=q["query"],
                duration_s=q["duration_s"], state=q["state"], wait_event_type=q["wait_event_type"],
                wait_event=q["wait_event"], usename=q["usename"], application_name=q["application_name"],
                severity=sev, detected_at=_now(), last_seen_at=_now())
            db.execute(stmt.on_conflict_do_update(
                index_elements=["pid", "query_start"],
                set_={"duration_s": stmt.excluded.duration_s, "last_seen_at": _now(),
                      "severity": stmt.excluded.severity, "wait_event": stmt.excluded.wait_event,
                      "wait_event_type": stmt.excluded.wait_event_type}))

    # ------------------------------------------------------------- alerts
    def process(self, findings: list[Finding]) -> dict[str, int]:
        counts = {"new": 0, "updated": 0, "resolved": 0, "emails": 0}
        thr = get_thresholds()
        keys = {x.key for x in findings}
        to_notify: list[tuple[Alert, bool]] = []   # (alert, escalated)
        with session_scope() as db:
            open_alerts = {a.dedup_key: a for a in db.execute(
                select(Alert).where(Alert.resolved_at.is_(None))).scalars()}
            for fd in findings:
                a = open_alerts.get(fd.key)
                if a:
                    escalated = SEV_RANK[fd.severity] > SEV_RANK[a.severity]
                    a.last_seen_at = _now()
                    a.occurrences += 1
                    a.observed_value = fd.observed
                    a.title, a.description = fd.title, fd.description
                    if escalated:
                        a.severity, a.threshold = fd.severity, fd.threshold
                        a.acknowledged = False
                        to_notify.append((a, True))
                    counts["updated"] += 1
                else:
                    a = Alert(severity=fd.severity, database_name=settings.db_name, metric_name=fd.metric,
                              dedup_key=fd.key, observed_value=fd.observed, threshold=fd.threshold,
                              unit=fd.unit, title=fd.title, description=fd.description,
                              query_id=fd.query_id, pid=fd.pid, recommended_action=fd.action,
                              details=fd.details, email_status="not_configured")
                    db.add(a)
                    to_notify.append((a, False))
                    counts["new"] += 1
            for k, a in open_alerts.items():
                if k not in keys and k.startswith(AUTO_RESOLVE_PREFIXES):
                    a.resolved_at = _now()
                    counts["resolved"] += 1
            db.flush()
            for a, escalated in to_notify:
                # an escalation (e.g. WARNING -> CRITICAL) is always worth a notification
                a.email_status = self._notify(a, 0 if escalated else thr["alert_cooldown_s"])
                if a.email_status == "sent":
                    counts["emails"] += 1
        return counts

    def _notify(self, a: Alert, cooldown: float) -> str:
        if a.severity == "INFO":
            return "skipped_info"
        if not email_configured():
            return "not_configured"
        family = a.dedup_key.split(":")[0]
        last = self.last_sent.get(family)
        if last and time.monotonic() - last < cooldown:
            return "suppressed_cooldown"
        status = send_alert_email({c.name: getattr(a, c.name) for c in Alert.__table__.columns})
        if status == "sent":
            self.last_sent[family] = time.monotonic()
        return status

    # ------------------------------------------------------------- status/heartbeat
    def _status(self, **kw) -> AgentStatus | None:
        try:
            with session_scope() as db:
                row = db.get(AgentStatus, 1)
                if row is None:
                    row = AgentStatus(id=1, enabled=settings.agent_autostart, state="stopped", errors=[])
                    db.add(row)
                for k, v in kw.items():
                    if k == "inc_cycles":
                        row.cycles = (row.cycles or 0) + 1
                    elif k == "error":
                        row.last_error, row.last_error_at = v, _now()
                        row.errors = ([{"at": _now().isoformat(), "error": v}] + list(row.errors or []))[:20]
                    else:
                        setattr(row, k, v)
                row.last_heartbeat_at = _now()
                row.instance = self.instance
                db.flush()
                db.expunge(row)
                return row
        except Exception:  # noqa: BLE001
            return None

    def cycle(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        started = _now()
        try:
            findings = self.collect()
        except Exception as exc:  # noqa: BLE001
            findings = [Finding("db_availability", "CRITICAL", "database_availability", 0, 1, "",
                                f"Monitoring query failed on {settings.db_name}",
                                f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}",
                                "Check database availability and the monitoring role's privileges.")]
        down = any(x.key == "db_availability" for x in findings)
        try:
            if self.pending and not down:
                findings = self.pending + findings
                self.pending = []
            counts = self.process(findings)
            self.db_was_down = down
            # Follow-up: open / refresh / close the incident summary report for this degradation.
            degraded = any(x.severity in ("WARNING", "CRITICAL") for x in findings)
            try:
                inc = incident_tracker.update(degraded)
                if inc:
                    counts["incident_report"] = inc["report_id"]
                    counts["incident_status"] = inc["status"]
            except Exception as exc:  # noqa: BLE001 - a report failure must never stop detection
                log_event(log, "incident report update failed", logging.WARNING, error=str(exc)[:200])
        except Exception as exc:  # noqa: BLE001  - DB unreachable: buffer and e-mail directly
            if down:
                if not self.db_was_down:
                    fd = findings[0]
                    self.pending = [fd]
                    if email_configured():
                        self.last_sent["db_availability"] = time.monotonic()  # don't re-send on persist
                        send_alert_email({"id": "pending", "severity": fd.severity, "title": fd.title,
                                          "database_name": settings.db_name, "metric_name": fd.metric,
                                          "observed_value": fd.observed, "threshold": fd.threshold,
                                          "unit": fd.unit, "description": fd.description,
                                          "recommended_action": fd.action})
                self.db_was_down = True
            log_event(log, "agent cycle could not persist", logging.WARNING, error=str(exc)[:200])
            return {"ok": False, "error": str(exc)[:200]}
        ms = round((time.perf_counter() - t0) * 1000, 1)
        extra: dict[str, Any] = {"error": findings[0].description} if down else {"last_success_at": _now()}
        self._status(last_run_at=started, last_cycle_ms=ms, inc_cycles=True, **extra)
        if counts["new"] or counts["resolved"] or counts.get("incident_status") == "recovered":
            log_event(log, "agent cycle", findings=len(findings), cycle_ms=ms, **counts)
        return {"ok": not down, "findings": len(findings), "cycle_ms": ms, **counts}

    def run_forever(self) -> None:
        log_event(log, "monitoring agent process started", instance=self.instance)
        self._status(state="starting", started_at=_now())
        while not self._stop.is_set():
            thr = get_thresholds(force=True)
            row = self._status()
            enabled = row.enabled if row is not None else True
            if enabled:
                res = self.cycle()
                self._status(state="running" if res.get("ok") else "error")
            else:
                self._status(state="stopped")
            self._stop.wait(thr["monitoring_interval_s"] if enabled else 2)

    def stop(self) -> None:
        self._stop.set()
