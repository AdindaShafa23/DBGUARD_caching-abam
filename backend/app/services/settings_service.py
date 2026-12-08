"""Runtime-configurable thresholds and limits, persisted in app_settings (key 'thresholds').

Defaults come from environment variables; values saved via PUT /api/settings/thresholds
override them and are shared with the separate monitoring-agent process.
"""
import time
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.database.session import session_scope
from app.models import AppSetting

_cache: tuple[float, dict[str, Any]] | None = None
TTL = 3.0

# key -> (min, max, description)
BOUNDS: dict[str, tuple[float, float, str]] = {
    "slow_query_warning_s": (0.1, 600, "Query duration that raises a WARNING (seconds)"),
    "slow_query_critical_s": (0.2, 3600, "Query duration that raises a CRITICAL (seconds)"),
    "connection_warning_pct": (1, 100, "Connection utilization WARNING (%)"),
    "connection_critical_pct": (1, 100, "Connection utilization CRITICAL (%)"),
    "lock_wait_warning_s": (0.1, 600, "Lock wait that raises a WARNING (seconds)"),
    "cache_hit_warning_pct": (1, 100, "Cache hit ratio below this raises a WARNING (%)"),
    "monitoring_interval_s": (2, 300, "Agent collection interval (seconds)"),
    "alert_cooldown_s": (10, 86400, "Minimum time between notifications for the same alert key"),
    "max_virtual_users": (1, 500, "Hard limit on simulation virtual users / concurrency"),
    "max_simulation_duration_s": (5, 3600, "Hard limit on simulation duration (seconds)"),
    "max_connection_pressure": (1, 1000, "Hard limit on extra connections opened by Scenario C"),
    "statement_timeout_ms": (100, 600000, "statement_timeout applied to lab queries (ms)"),
}


def defaults() -> dict[str, Any]:
    s = get_settings()
    return {
        "slow_query_warning_s": s.slow_query_threshold,
        "slow_query_critical_s": s.slow_query_critical_threshold,
        "connection_warning_pct": s.connection_warning_threshold,
        "connection_critical_pct": s.connection_critical_threshold,
        "lock_wait_warning_s": 5.0,
        "cache_hit_warning_pct": 90.0,
        "monitoring_interval_s": s.monitoring_interval,
        "alert_cooldown_s": 300,
        "max_virtual_users": s.max_virtual_users,
        "max_simulation_duration_s": s.max_simulation_duration,
        "max_connection_pressure": s.max_connection_pressure,
        "statement_timeout_ms": s.statement_timeout_ms,
    }


def get_thresholds(force: bool = False) -> dict[str, Any]:
    global _cache
    now = time.monotonic()
    if not force and _cache and now - _cache[0] < TTL:
        return dict(_cache[1])
    values = defaults()
    try:
        with session_scope() as db:
            row = db.execute(select(AppSetting).where(AppSetting.key == "thresholds")).scalar_one_or_none()
            if row and isinstance(row.value, dict):
                values.update({k: v for k, v in row.value.items() if k in BOUNDS})
    except Exception:  # noqa: BLE001 - DB down: fall back to env defaults
        pass
    _cache = (now, values)
    return dict(values)


def validate(update: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for k, v in update.items():
        if k not in BOUNDS:
            raise ValueError(f"Unknown setting '{k}'")
        lo, hi, _ = BOUNDS[k]
        try:
            fv = float(v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"'{k}' must be numeric") from exc
        if not lo <= fv <= hi:
            raise ValueError(f"'{k}' must be between {lo} and {hi}")
        clean[k] = int(fv) if k.startswith(("max_", "monitoring_interval", "alert_cooldown",
                                            "statement_timeout")) else fv
    merged = {**get_thresholds(force=True), **clean}
    if merged["slow_query_critical_s"] <= merged["slow_query_warning_s"]:
        raise ValueError("slow_query_critical_s must be greater than slow_query_warning_s")
    if merged["connection_critical_pct"] <= merged["connection_warning_pct"]:
        raise ValueError("connection_critical_pct must be greater than connection_warning_pct")
    return clean


def save_thresholds(update: dict[str, Any]) -> dict[str, Any]:
    global _cache
    clean = validate(update)
    with session_scope() as db:
        row = db.get(AppSetting, "thresholds")
        current = dict(row.value) if row else {}
        current.update(clean)
        if row:
            row.value = current
        else:
            db.add(AppSetting(key="thresholds", value=current))
    _cache = None
    return get_thresholds(force=True)
