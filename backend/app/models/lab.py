"""Simulation, performance testing, monitoring and incident tables."""
from datetime import datetime

from sqlalchemy import (BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String,
                        Text, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.session import Base

TS = DateTime(timezone=True)


# ---------------------------------------------------------------- simulation
class SimulationRun(Base):
    __tablename__ = "simulation_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scenario: Mapped[str] = mapped_column(String(32), index=True)
    label: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), index=True)  # running|completed|stopped|failed
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    total_ops: Mapped[int] = mapped_column(Integer, default=0)
    success_ops: Mapped[int] = mapped_column(Integer, default=0)
    failed_ops: Mapped[int] = mapped_column(Integer, default=0)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p50_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p99_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    throughput_ops: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_db_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    errors: Mapped[dict] = mapped_column(JSONB, default=dict)     # error class -> count
    result: Mapped[dict] = mapped_column(JSONB, default=dict)     # scenario-specific details
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class SimulationMetric(Base):
    __tablename__ = "simulation_metrics"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("simulation_runs.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    elapsed_s: Mapped[float] = mapped_column(Float)
    active_workers: Mapped[int] = mapped_column(Integer)
    ops_total: Mapped[int] = mapped_column(Integer)
    errors_total: Mapped[int] = mapped_column(Integer)
    ops_per_sec: Mapped[float] = mapped_column(Float)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    db_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    db_waiting: Mapped[int | None] = mapped_column(Integer, nullable=True)
    probe_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)


# ------------------------------------------------------- performance testing
class PerformanceTest(Base):
    __tablename__ = "performance_tests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile: Mapped[str] = mapped_column(String(16), index=True)  # baseline|load|spike
    label: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), index=True)
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_vus: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_requests: Mapped[int | None] = mapped_column(Integer, nullable=True)
    successful_requests: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failed_requests: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    med_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p90_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p99_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    requests_per_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    timeline: Mapped[list] = mapped_column(JSONB, default=list)   # per-second buckets
    raw_summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    log_tail: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


# ------------------------------------------------------ monitoring/incidents
class SlowQueryLog(Base):
    __tablename__ = "slow_query_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    detected_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    pid: Mapped[int] = mapped_column(Integer)
    query_start: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    query_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    query_text: Mapped[str] = mapped_column(Text)          # literals masked
    duration_s: Mapped[float] = mapped_column(Float)
    state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    wait_event_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    wait_event: Mapped[str | None] = mapped_column(String(64), nullable=True)
    usename: Mapped[str | None] = mapped_column(String(64), nullable=True)
    application_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    severity: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(32), default="pg_stat_activity")
    __table_args__ = (Index("uq_slow_query_pid_start", "pid", "query_start", unique=True),)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    severity: Mapped[str] = mapped_column(String(16), index=True)  # INFO|WARNING|CRITICAL
    database_name: Mapped[str] = mapped_column(String(64))
    metric_name: Mapped[str] = mapped_column(String(64), index=True)
    dedup_key: Mapped[str] = mapped_column(String(128), index=True)
    observed_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(16), default="")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    query_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recommended_action: Mapped[str] = mapped_column(Text)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    email_status: Mapped[str] = mapped_column(String(32), default="not_configured")
    details: Mapped[dict] = mapped_column(JSONB, default=dict)


class AgentStatus(Base):
    __tablename__ = "agent_status"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # single row, id=1
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    state: Mapped[str] = mapped_column(String(16), default="stopped")  # running|stopped|error
    instance: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    cycles: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSONB, default=list)  # recent error log (bounded)
    last_cycle_ms: Mapped[float | None] = mapped_column(Float, nullable=True)


# --------------------------------------------------------------- support tables
class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class MetricSnapshot(Base):
    """Periodic sample of real PostgreSQL statistics used for dashboard history."""
    __tablename__ = "metric_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now(), index=True)
    db_up: Mapped[bool] = mapped_column(Boolean)
    total_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idle_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idle_in_tx: Mapped[int | None] = mapped_column(Integer, nullable=True)
    waiting_sessions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tps: Mapped[float | None] = mapped_column(Float, nullable=True)
    commits_per_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    rollbacks_per_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cache_hit_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_query_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    slow_queries: Mapped[int | None] = mapped_column(Integer, nullable=True)
    longest_query_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    deadlocks_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    lock_waits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    temp_bytes_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class QueryAnalysis(Base):
    __tablename__ = "query_analyses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), index=True)
    template_id: Mapped[str] = mapped_column(String(64), index=True)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    analyzed: Mapped[bool] = mapped_column(Boolean, default=False)  # EXPLAIN ANALYZE?
    context: Mapped[str] = mapped_column(String(32), default="manual")  # manual|before|after|simulation
    execution_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    planning_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    rows_returned: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    plan: Mapped[dict] = mapped_column(JSONB, default=dict)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)  # parsed nodes, index usage
    recommendations: Mapped[list] = mapped_column(JSONB, default=list)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class OptimizationComparison(Base):
    __tablename__ = "optimization_comparisons"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    before_analysis_id: Mapped[int | None] = mapped_column(ForeignKey("query_analyses.id"), nullable=True)
    after_analysis_id: Mapped[int | None] = mapped_column(ForeignKey("query_analyses.id"), nullable=True)
    before_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    after_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    before_samples: Mapped[list] = mapped_column(JSONB, default=list)
    after_samples: Mapped[list] = mapped_column(JSONB, default=list)
    improvement_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    index_name: Mapped[str] = mapped_column(String(64))
    index_used_after: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class InterventionLog(Base):
    __tablename__ = "intervention_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    pid: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))      # cancel|terminate
    dry_run: Mapped[bool] = mapped_column(Boolean)
    executed: Mapped[bool] = mapped_column(Boolean, default=False)
    result: Mapped[str] = mapped_column(Text)
    checks: Mapped[list] = mapped_column(JSONB, default=list)
    requested_by: Mapped[str] = mapped_column(String(64), default="dashboard")
    query_text: Mapped[str | None] = mapped_column(Text, nullable=True)


class IncidentReport(Base):
    """Automatically generated summary of one degradation episode (or a manual time window)."""
    __tablename__ = "incident_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    status: Mapped[str] = mapped_column(String(16), index=True)      # ongoing | recovered | window
    trigger: Mapped[str] = mapped_column(String(16), default="auto")  # auto | manual
    started_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    last_degraded_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    healthy_checks: Mapped[int] = mapped_column(Integer, default=0)   # consecutive healthy agent cycles
    follow_ups: Mapped[int] = mapped_column(Integer, default=0)       # times the agent refreshed it
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)        # headline numbers
    content: Mapped[dict] = mapped_column(JSONB, default=dict)        # all report sections
    markdown: Mapped[str] = mapped_column(Text, default="")
    email_status: Mapped[str] = mapped_column(String(64), default="not_sent")
    email_sent_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
