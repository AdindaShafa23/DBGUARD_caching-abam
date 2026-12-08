"""Performance testing (k6) endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import bad_request, not_found
from app.database.session import get_db
from app.models import PerformanceTest
from app.schemas.schemas import PerformanceStartRequest, PerformanceTestOut
from app.testing.k6_runner import PROFILES, k6_available, perf_manager

router = APIRouter(prefix="/api/performance-tests", tags=["performance"])

COMPARE_FIELDS = ["total_requests", "successful_requests", "failed_requests", "avg_latency_ms",
                  "med_latency_ms", "p90_latency_ms", "p95_latency_ms", "p99_latency_ms", "max_latency_ms",
                  "requests_per_sec", "error_rate", "duration_s", "max_vus"]


def _out(row: PerformanceTest, full: bool = False) -> dict:
    d = PerformanceTestOut.model_validate(row).model_dump()
    if not full:
        d["timeline"] = None
        d["log_tail"] = None
    d["live"] = perf_manager.live(row.id)
    return d


@router.get("/profiles")
def profiles():
    return {"profiles": PROFILES, "k6_available": bool(k6_available()),
            "running": perf_manager.current.id if perf_manager.current else None}


@router.post("/start", status_code=201, response_model=PerformanceTestOut)
def start(req: PerformanceStartRequest, db: Session = Depends(get_db)):
    try:
        test_id = perf_manager.start(req.profile, req.label, req.vus, req.duration_s, req.think_ms)
    except ValueError as exc:
        raise bad_request(exc) from exc
    except RuntimeError as exc:
        raise bad_request(exc, 409 if "already running" in str(exc) else 503) from exc
    return _out(db.get(PerformanceTest, test_id))


@router.post("/{test_id}/stop", response_model=PerformanceTestOut)
def stop(test_id: int, db: Session = Depends(get_db)):
    row = db.get(PerformanceTest, test_id)
    if not row:
        raise not_found("Performance test")
    if not perf_manager.stop(test_id):
        raise bad_request(Exception(f"Test {test_id} is not running (status: {row.status})"), 409)
    return _out(row)


@router.get("", response_model=list[PerformanceTestOut])
def list_tests(profile: str | None = None, limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    q = select(PerformanceTest).order_by(PerformanceTest.id.desc()).limit(limit)
    if profile:
        q = q.where(PerformanceTest.profile == profile)
    return [_out(r) for r in db.execute(q).scalars()]


@router.get("/compare")
def compare(ids: str = Query(..., description="Comma-separated test ids, e.g. 3,5,8"), db: Session = Depends(get_db)):
    try:
        id_list = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError as exc:
        raise HTTPException(422, "ids must be comma-separated integers") from exc
    if not 2 <= len(id_list) <= 6:
        raise HTTPException(422, "Provide between 2 and 6 test ids")
    rows = {r.id: r for r in db.execute(select(PerformanceTest).where(PerformanceTest.id.in_(id_list))).scalars()}
    missing = [i for i in id_list if i not in rows]
    if missing:
        raise HTTPException(404, f"Performance test(s) not found: {missing}")
    tests = [rows[i] for i in id_list]
    base = tests[0]
    out = []
    for t in tests:
        entry = {"id": t.id, "profile": t.profile, "label": t.label, "status": t.status,
                 "started_at": t.started_at, "metrics": {f: getattr(t, f) for f in COMPARE_FIELDS},
                 "delta_vs_first_pct": {}}
        for f in COMPARE_FIELDS:
            b, v = getattr(base, f), getattr(t, f)
            entry["delta_vs_first_pct"][f] = round((v - b) / b * 100, 2) if b and v is not None else None
        out.append(entry)
    return {"baseline_id": base.id, "tests": out}


@router.get("/{test_id}", response_model=PerformanceTestOut)
def get_test(test_id: int, db: Session = Depends(get_db)):
    row = db.get(PerformanceTest, test_id)
    if not row:
        raise not_found("Performance test")
    return _out(row, full=True)
