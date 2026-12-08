"""Incident summary report endpoints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.notifier import email_configured
from app.api.deps import not_found
from app.database.session import get_db
from app.models import IncidentReport
from app.services import incident_report as ir

router = APIRouter(prefix="/api/reports", tags=["reports"])


class GenerateRequest(BaseModel):
    minutes: int | None = Field(None, ge=1, le=1440, description="Report on the last N minutes")
    start: datetime | None = None
    end: datetime | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.minutes is None and self.start is None:
            raise ValueError("Provide either 'minutes' or 'start' (and optionally 'end')")
        if self.start and self.end and self.end <= self.start:
            raise ValueError("'end' must be after 'start'")
        return self


def _out(r: IncidentReport, full: bool) -> dict:
    d = {"id": r.id, "created_at": r.created_at, "updated_at": r.updated_at, "status": r.status,
         "trigger": r.trigger, "started_at": r.started_at, "ended_at": r.ended_at, "title": r.title,
         "summary": r.summary, "follow_ups": r.follow_ups, "healthy_checks": r.healthy_checks,
         "recovery_cycles_required": ir.RECOVERY_CYCLES, "email_status": r.email_status,
         "email_sent_at": r.email_sent_at}
    if full:
        d["content"] = r.content
        d["markdown"] = r.markdown
    return d


@router.get("")
def list_reports(status: Literal["ongoing", "recovered", "window"] | None = None,
                 limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    q = select(IncidentReport).order_by(IncidentReport.id.desc()).limit(limit)
    if status:
        q = q.where(IncidentReport.status == status)
    return [_out(r, False) for r in db.execute(q).scalars()]


@router.post("/generate", status_code=201)
def generate(req: GenerateRequest, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    if req.minutes is not None:
        start, end = now - timedelta(minutes=req.minutes), now
    else:
        start = req.start if req.start.tzinfo else req.start.replace(tzinfo=timezone.utc)
        end = req.end or now
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
    report_id = ir.create_window_report(start, min(end, now))
    return _out(db.get(IncidentReport, report_id), True)


@router.get("/{report_id}")
def get_report(report_id: int, db: Session = Depends(get_db)):
    r = db.get(IncidentReport, report_id)
    if not r:
        raise not_found("Incident report")
    return _out(r, True)


@router.get("/{report_id}/markdown", response_class=PlainTextResponse)
def get_markdown(report_id: int, db: Session = Depends(get_db)):
    r = db.get(IncidentReport, report_id)
    if not r:
        raise not_found("Incident report")
    return PlainTextResponse(r.markdown, media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="dbguard-incident-{r.id}.md"'})


@router.post("/{report_id}/email")
def email(report_id: int, db: Session = Depends(get_db)):
    if not db.get(IncidentReport, report_id):
        raise not_found("Incident report")
    if not email_configured():
        raise HTTPException(409, "E-mail is not configured (set SMTP_HOST and ALERT_EMAIL)")
    status = ir.email_report(report_id)
    if status != "sent":
        raise HTTPException(502, f"E-mail could not be sent: {status}")
    return {"report_id": report_id, "email_status": status}
