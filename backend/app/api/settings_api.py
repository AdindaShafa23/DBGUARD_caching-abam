"""Settings endpoints (thresholds and limits; no secrets are ever returned)."""
from fastapi import APIRouter

from app.agent.notifier import email_configured
from app.api.deps import bad_request
from app.core.config import get_settings
from app.monitoring import collector
from app.schemas.schemas import ThresholdsUpdate
from app.services.settings_service import BOUNDS, get_thresholds, save_thresholds
from app.testing.k6_runner import k6_available

router = APIRouter(prefix="/api/settings", tags=["settings"])
settings = get_settings()


@router.get("")
def get_all():
    up, ms, err = collector.ping()
    return {
        "thresholds": get_thresholds(force=True),
        "bounds": {k: {"min": lo, "max": hi, "description": d} for k, (lo, hi, d) in BOUNDS.items()},
        "environment": {
            "name": settings.environment_name, "database": settings.db_name,
            "database_up": up, "database_latency_ms": ms, "database_error": err,
            "prometheus_url": settings.prometheus_public_url, "grafana_url": settings.grafana_public_url,
            "email_configured": email_configured(),
            "alert_email": (settings.alert_email[:2] + "***" + settings.alert_email[settings.alert_email.find("@"):])
            if "@" in settings.alert_email else None,
            "smtp_host": settings.smtp_host or None,
            "intervention_enabled": settings.intervention_enabled,
            "k6_available": bool(k6_available()),
            "agent_mode": "embedded" if settings.agent_embedded else "separate process",
            "sampler_interval_s": settings.sampler_interval,
        },
    }


@router.put("/thresholds")
def put_thresholds(body: ThresholdsUpdate):
    try:
        return {"thresholds": save_thresholds(body.values)}
    except ValueError as exc:
        raise bad_request(exc) from exc
