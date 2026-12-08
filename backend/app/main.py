"""DBGuard API — PostgreSQL performance degradation simulation, monitoring & intervention platform."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import make_asgi_app
from sqlalchemy import exc as sa_exc

from app.api import alerts, dashboard, monitoring, performance, queries, reports, settings_api, simulations, workload
from app.core.config import get_settings
from app.core.logging import log_event, setup_logging
from app.database.session import session_scope
from app.models import AgentStatus
from app.monitoring.sampler import sampler
from app.simulation.engine import manager
from app.testing.k6_runner import perf_manager

settings = get_settings()
setup_logging()
log = logging.getLogger("dbguard.api")


def _startup_db_housekeeping() -> None:
    try:
        n = manager.mark_orphans()
        perf_manager.mark_orphans()
        with session_scope() as db:
            if db.get(AgentStatus, 1) is None:
                db.add(AgentStatus(id=1, enabled=settings.agent_autostart, state="stopped", errors=[]))
        log_event(log, "startup housekeeping done", orphaned_simulations=n)
    except Exception as exc:  # noqa: BLE001 - DB may be down at start; API still serves health/errors
        log_event(log, "startup housekeeping skipped", logging.WARNING, error=str(exc)[:200])


@asynccontextmanager
async def lifespan(app: FastAPI):
    _startup_db_housekeeping()
    sampler.start()
    agent = None
    if settings.agent_embedded:
        from app.agent.agent import MonitoringAgent
        agent = MonitoringAgent()
        threading.Thread(target=agent.run_forever, daemon=True, name="dbguard-agent").start()
    log_event(log, "DBGuard API started", environment=settings.environment_name, db=settings.db_name,
              agent_embedded=settings.agent_embedded)
    yield
    sampler.stop()
    if agent:
        agent.stop()
    for run_id in list(manager.active):
        manager.stop(run_id)


app = FastAPI(
    title="DBGuard API",
    version="1.0.0",
    description="PostgreSQL Performance Degradation Simulation, Monitoring & Automated Intervention Platform. "
                "All workloads run against an isolated experimental database.",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(sa_exc.OperationalError)
async def db_unavailable(_: Request, exc: sa_exc.OperationalError):
    return JSONResponse(status_code=503, content={
        "detail": f"Database unavailable: {str(exc.orig).splitlines()[0][:200] if exc.orig else 'connection failed'}"})


@app.exception_handler(sa_exc.TimeoutError)
async def pool_timeout(_: Request, exc: sa_exc.TimeoutError):
    return JSONResponse(status_code=503, content={"detail": "Database connection pool exhausted, retry shortly"})


for r in (dashboard.router, monitoring.router, simulations.router, queries.router, performance.router,
          alerts.router, reports.router, settings_api.router, workload.router):
    app.include_router(r)

app.mount("/metrics", make_asgi_app())


@app.get("/", include_in_schema=False)
def root():
    return {"name": "DBGuard API", "docs": "/docs", "health": "/api/health"}
