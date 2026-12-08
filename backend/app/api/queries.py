"""Query Analyzer endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import bad_request, not_found
from app.database.session import get_db
from app.models import OptimizationComparison, QueryAnalysis, SlowQueryLog
from app.monitoring import collector
from app.schemas.schemas import AnalyzeRequest, OptimizationRunRequest
from app.services import query_analyzer as qa
from app.services.query_templates import TEMPLATES

router = APIRouter(prefix="/api/queries", tags=["queries"])


@router.get("/templates")
def templates():
    return [t.public() for t in TEMPLATES.values()]


@router.get("/slow")
def slow(limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    rows = db.execute(select(SlowQueryLog).order_by(SlowQueryLog.detected_at.desc()).limit(limit)).scalars().all()
    try:
        statements = collector.top_statements(20, "mean")
    except Exception:  # noqa: BLE001
        statements = []
    return {"detected": [{c.name: getattr(r, c.name) for c in SlowQueryLog.__table__.columns} for r in rows],
            "top_statements": statements,
            "pg_stat_statements_available": collector.pg_stat_statements_available()}


@router.get("/history")
def history(limit: int = Query(50, ge=1, le=500), template_id: str | None = None, db: Session = Depends(get_db)):
    q = select(QueryAnalysis).order_by(QueryAnalysis.id.desc()).limit(limit)
    if template_id:
        q = q.where(QueryAnalysis.template_id == template_id)
    return [qa.serialize(r, include_plan=False) for r in db.execute(q).scalars()]


@router.post("/analyze")
def analyze(req: AnalyzeRequest):
    try:
        return qa.analyze(req.template_id, req.params, req.analyze, "manual")
    except ValueError as exc:
        raise bad_request(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422 if "canceling statement" in str(exc) else 503,
                            detail=f"Analysis failed: {exc}") from exc


@router.get("/indexes")
def indexes(table: str | None = None):
    return collector.index_info(table)


@router.get("/optimizations")
def optimizations(db: Session = Depends(get_db)):
    rows = db.execute(select(OptimizationComparison).order_by(OptimizationComparison.id.desc()).limit(30)).scalars()
    return {"cases": qa.cases_status(), "comparisons": [qa.serialize_comparison(r) for r in rows]}


@router.get("/optimizations/{comparison_id}")
def optimization_detail(comparison_id: int, db: Session = Depends(get_db)):
    c = db.get(OptimizationComparison, comparison_id)
    if not c:
        raise not_found("Comparison")
    return qa.serialize_comparison(c, db.get(QueryAnalysis, c.before_analysis_id),
                                   db.get(QueryAnalysis, c.after_analysis_id))


@router.post("/optimizations/run")
def run_optimization(req: OptimizationRunRequest):
    try:
        return qa.run_case(req.case_id, req.params, req.samples, req.keep_index)
    except ValueError as exc:
        raise bad_request(exc) from exc
    except RuntimeError as exc:
        raise bad_request(exc, 409) from exc


@router.post("/optimizations/{case_id}/reset")
def reset_optimization(case_id: str):
    try:
        qa.drop_case_index(case_id)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return {"case_id": case_id, "index_present": False}


@router.get("/{analysis_id}/plan")
def plan(analysis_id: int, db: Session = Depends(get_db)):
    r = db.get(QueryAnalysis, analysis_id)
    if not r:
        raise not_found("Query analysis")
    out = qa.serialize(r)
    out["sql"] = TEMPLATES[r.template_id].public()["sql"] if r.template_id in TEMPLATES else None
    return out
