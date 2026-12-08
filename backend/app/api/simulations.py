"""Simulation Lab endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import bad_request, not_found
from app.database.session import get_db
from app.models import SimulationMetric, SimulationRun
from app.schemas.schemas import SimulationMetricOut, SimulationRunOut, SimulationStartRequest
from app.services.query_templates import TEMPLATES
from app.simulation.engine import SimulationError, manager

router = APIRouter(prefix="/api/simulations", tags=["simulations"])


def _out(row: SimulationRun) -> dict:
    d = SimulationRunOut.model_validate(row).model_dump()
    d["live"] = manager.live(row.id)
    return d


@router.get("", response_model=list[SimulationRunOut])
def list_runs(scenario: str | None = None, limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    q = select(SimulationRun).order_by(SimulationRun.id.desc()).limit(limit)
    if scenario:
        q = q.where(SimulationRun.scenario == scenario)
    return [_out(r) for r in db.execute(q).scalars()]


@router.get("/catalog")
def catalog():
    """Scenario descriptions, defaults and the heavy-query templates the UI may offer."""
    return {
        "scenarios": {
            "concurrent_spike": "Sudden increase of concurrent application users (FRS registration peak).",
            "heavy_query": "Expensive analytical queries (data-warehouse synchronization).",
            "connection_pressure": "Growing number of open database connections.",
        },
        "templates": [t.public() for t in TEMPLATES.values() if t.heavy],
        "default_levels": [10, 25, 50, 100],
    }


@router.post("/start", status_code=201, response_model=SimulationRunOut)
def start(req: SimulationStartRequest, db: Session = Depends(get_db)):
    try:
        run_id = manager.start(req.scenario, req.label, req.config)
    except SimulationError as exc:
        raise bad_request(exc, 409 if "already running" in str(exc) or "At most" in str(exc) else 422) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc
    return _out(db.get(SimulationRun, run_id))


@router.post("/{run_id}/stop", response_model=SimulationRunOut)
def stop(run_id: int, db: Session = Depends(get_db)):
    row = db.get(SimulationRun, run_id)
    if not row:
        raise not_found("Simulation run")
    if not manager.stop(run_id):
        raise bad_request(Exception(f"Simulation {run_id} is not running (status: {row.status})"), 409)
    return _out(row)


@router.get("/{run_id}", response_model=SimulationRunOut)
def get_run(run_id: int, db: Session = Depends(get_db)):
    row = db.get(SimulationRun, run_id)
    if not row:
        raise not_found("Simulation run")
    return _out(row)


@router.get("/{run_id}/results")
def results(run_id: int, db: Session = Depends(get_db)):
    row = db.get(SimulationRun, run_id)
    if not row:
        raise not_found("Simulation run")
    metrics = db.execute(select(SimulationMetric).where(SimulationMetric.run_id == run_id)
                         .order_by(SimulationMetric.ts)).scalars().all()
    return {"run": _out(row), "metrics": [SimulationMetricOut.model_validate(m).model_dump() for m in metrics]}
