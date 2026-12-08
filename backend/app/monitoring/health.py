"""Health evaluation from real snapshot data and configurable thresholds."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

STALE_AFTER_S = 30


def evaluate(snap: dict[str, Any] | None, snap_at: datetime | None, thr: dict[str, Any],
             new_deadlocks: int = 0) -> dict[str, Any]:
    """Return {'status': HEALTHY|WARNING|CRITICAL|UNKNOWN, 'reasons': [...]}."""
    if snap is None or snap_at is None:
        return {"status": "UNKNOWN", "reasons": ["No monitoring sample collected yet"]}
    age = (datetime.now(timezone.utc) - snap_at).total_seconds()
    if age > STALE_AFTER_S:
        return {"status": "UNKNOWN", "reasons": [f"Latest sample is stale ({int(age)}s old)"]}
    if not snap.get("db_up"):
        return {"status": "CRITICAL",
                "reasons": [f"Database unreachable: {snap.get('error') or 'connection failed'}"]}

    crit: list[str] = []
    warn: list[str] = []
    mc = snap.get("max_connections") or 0
    util = 100.0 * (snap.get("total_connections") or 0) / mc if mc else None
    if util is not None:
        if util >= thr["connection_critical_pct"]:
            crit.append(f"Connection utilization {util:.1f}% ≥ {thr['connection_critical_pct']}%")
        elif util >= thr["connection_warning_pct"]:
            warn.append(f"Connection utilization {util:.1f}% ≥ {thr['connection_warning_pct']}%")
    longest = snap.get("longest_query_s") or 0
    if longest >= thr["slow_query_critical_s"]:
        crit.append(f"Query running {longest:.1f}s ≥ {thr['slow_query_critical_s']}s")
    elif (snap.get("slow_queries") or 0) > 0:
        warn.append(f"{snap['slow_queries']} active quer{'y' if snap['slow_queries'] == 1 else 'ies'} "
                    f"≥ {thr['slow_query_warning_s']}s")
    if (snap.get("lock_waits") or 0) > 0:
        warn.append(f"{snap['lock_waits']} session(s) waiting on locks")
    if new_deadlocks > 0:
        crit.append(f"{new_deadlocks} new deadlock(s) detected")
    chr_ = snap.get("cache_hit_ratio")
    if chr_ is not None and chr_ < thr["cache_hit_warning_pct"]:
        warn.append(f"Cache hit ratio {chr_:.2f}% < {thr['cache_hit_warning_pct']}%")
    if crit:
        return {"status": "CRITICAL", "reasons": crit + warn}
    if warn:
        return {"status": "WARNING", "reasons": warn}
    return {"status": "HEALTHY", "reasons": ["All monitored metrics within thresholds"]}


STATE_CODE = {"UNKNOWN": 0, "HEALTHY": 1, "WARNING": 2, "CRITICAL": 3}
