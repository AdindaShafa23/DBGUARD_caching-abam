"""Alerts, monitoring agent control and guarded intervention endpoints."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.notifier import email_configured
from app.api.dashboard import agent_summary
from app.api.deps import bad_request, not_found
from app.core.config import get_settings
from app.database.session import get_db
from app.models import AgentStatus, Alert, InterventionLog
from app.schemas.schemas import AcknowledgeRequest, AlertOut, InterventionRequest
from app.services import intervention

router = APIRouter(tags=["alerts"])
settings = get_settings()


@router.get("/api/alerts", response_model=list[AlertOut])
def list_alerts(status: Literal["open", "resolved", "all"] = "all",
                severity: Literal["INFO", "WARNING", "CRITICAL"] | None = None,
                acknowledged: bool | None = None, limit: int = Query(100, ge=1, le=1000),
                db: Session = Depends(get_db)):
    q = select(Alert).order_by(Alert.created_at.desc()).limit(limit)
    if status == "open":
        q = q.where(Alert.resolved_at.is_(None))
    elif status == "resolved":
        q = q.where(Alert.resolved_at.isnot(None))
    if severity:
        q = q.where(Alert.severity == severity)
    if acknowledged is not None:
        q = q.where(Alert.acknowledged.is_(acknowledged))
    return list(db.execute(q).scalars())


@router.get("/api/alerts/summary")
def summary(db: Session = Depends(get_db)):
    rows = db.execute(select(Alert.severity, func.count()).where(
        Alert.resolved_at.is_(None), Alert.acknowledged.is_(False)).group_by(Alert.severity)).all()
    total = db.execute(select(func.count()).select_from(Alert)).scalar_one()
    return {"open_unacknowledged": {s: n for s, n in rows}, "total": total}


@router.get("/api/alerts/{alert_id}", response_model=AlertOut)
def get_alert(alert_id: int, db: Session = Depends(get_db)):
    a = db.get(Alert, alert_id)
    if not a:
        raise not_found("Alert")
    return a


@router.post("/api/alerts/{alert_id}/acknowledge", response_model=AlertOut)
def acknowledge(alert_id: int, req: AcknowledgeRequest | None = None, db: Session = Depends(get_db)):
    a = db.get(Alert, alert_id)
    if not a:
        raise not_found("Alert")
    if not a.acknowledged:
        a.acknowledged = True
        a.acknowledged_at = datetime.now(timezone.utc)
        a.acknowledged_by = (req.acknowledged_by if req else "dashboard-user")
        db.commit()
        db.refresh(a)
    return a


# ---------------------------------------------------------------- agent
def _agent_out(db: Session) -> dict:
    row = db.get(AgentStatus, 1)
    base = agent_summary(db)
    if row is None:
        return {**base, "email_configured": email_configured(), "errors": []}
    return {**base, "instance": row.instance, "started_at": row.started_at,
            "last_heartbeat_at": row.last_heartbeat_at, "last_run_at": row.last_run_at,
            "last_success_at": row.last_success_at, "last_error": row.last_error,
            "last_error_at": row.last_error_at, "cycles": row.cycles, "last_cycle_ms": row.last_cycle_ms,
            "errors": row.errors or [], "email_configured": email_configured(),
            "mode": "embedded" if settings.agent_embedded else "separate process"}


@router.get("/api/agent/status")
def agent_status(db: Session = Depends(get_db)):
    return _agent_out(db)


def _set_enabled(db: Session, enabled: bool) -> dict:
    row = db.get(AgentStatus, 1)
    if row is None:
        row = AgentStatus(id=1, enabled=enabled, state="stopped", errors=[])
        db.add(row)
    row.enabled = enabled
    db.commit()
    return _agent_out(db)


@router.post("/api/agent/start")
def agent_start(db: Session = Depends(get_db)):
    return _set_enabled(db, True)


@router.post("/api/agent/stop")
def agent_stop(db: Session = Depends(get_db)):
    return _set_enabled(db, False)


@router.post("/api/agent/run-once")
def agent_run_once():
    """Run a single detection cycle synchronously (useful for demos and tests)."""
    from app.agent.agent import MonitoringAgent
    return MonitoringAgent().cycle()


# ---------------------------------------------------------------- intervention
@router.post("/api/interventions")
def intervene(req: InterventionRequest):
    try:
        return intervention.request(req.pid, req.action, req.dry_run, req.confirm)
    except ValueError as exc:
        raise bad_request(exc) from exc


@router.get("/api/interventions")
def interventions(limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    rows = db.execute(select(InterventionLog).order_by(InterventionLog.id.desc()).limit(limit)).scalars()
    return {"enabled": settings.intervention_enabled,
            "items": [{c.name: getattr(r, c.name) for c in InterventionLog.__table__.columns} for r in rows]}
