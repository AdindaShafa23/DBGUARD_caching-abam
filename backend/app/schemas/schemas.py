"""Pydantic request/response schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ simulation
class ConcurrentSpikeConfig(BaseModel):
    virtual_users: int = Field(25, ge=1, le=500)
    ramp_up_s: int = Field(10, ge=0, le=600)
    duration_s: int = Field(60, ge=5, le=3600)
    requests_per_user: int = Field(0, ge=0, le=100000, description="0 = unlimited until duration")
    workload_type: Literal["select", "insert", "update", "mixed"] = "mixed"
    think_time_ms: int = Field(50, ge=0, le=5000)
    background_sync: bool = Field(False, description="Run the warehouse-sync heavy query in parallel")


class HeavyQueryConfig(BaseModel):
    template_ids: list[str] = Field(default_factory=lambda: ["revenue_by_category_month"], min_length=1,
                                    max_length=6)
    params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    concurrency: int = Field(2, ge=1, le=20)
    duration_s: int = Field(60, ge=5, le=3600)
    iterations: int = Field(0, ge=0, le=10000, description="0 = until duration")
    capture_plans: bool = True


class ConnectionPressureConfig(BaseModel):
    connections: int = Field(30, ge=1, le=1000)
    mode: Literal["idle", "active", "idle_in_transaction", "lock_contention"] = "active"
    ramp_up_s: int = Field(5, ge=0, le=600)
    duration_s: int = Field(60, ge=5, le=3600)
    sleep_s: float = Field(3.0, ge=0.1, le=60, description="pg_sleep per query in 'active' mode")
    hold_s: float = Field(3.0, ge=0.1, le=60, description="Lock hold time in 'lock_contention' mode")


class SimulationStartRequest(BaseModel):
    scenario: Literal["concurrent_spike", "heavy_query", "connection_pressure"]
    label: str = Field("", max_length=128)
    config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_config(self):
        model = {"concurrent_spike": ConcurrentSpikeConfig, "heavy_query": HeavyQueryConfig,
                 "connection_pressure": ConnectionPressureConfig}[self.scenario]
        self.config = model(**self.config).model_dump()
        return self


class SimulationRunOut(ORM):
    id: int
    scenario: str
    label: str
    status: str
    config: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None
    total_ops: int
    success_ops: int
    failed_ops: int
    avg_latency_ms: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    p99_latency_ms: float | None
    max_latency_ms: float | None
    throughput_ops: float | None
    peak_db_connections: int | None
    errors: dict[str, Any]
    result: dict[str, Any]
    error_message: str | None
    live: dict[str, Any] | None = None


class SimulationMetricOut(ORM):
    ts: datetime
    elapsed_s: float
    active_workers: int
    ops_total: int
    errors_total: int
    ops_per_sec: float
    avg_latency_ms: float | None
    p95_latency_ms: float | None
    db_connections: int | None
    db_waiting: int | None
    probe_latency_ms: float | None


# ------------------------------------------------------------------ queries
class AnalyzeRequest(BaseModel):
    template_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    analyze: bool = Field(True, description="EXPLAIN ANALYZE (executes the read-only query)")


class OptimizationRunRequest(BaseModel):
    case_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    samples: int = Field(5, ge=1, le=20)
    keep_index: bool = True


# ------------------------------------------------------------------ performance
class PerformanceStartRequest(BaseModel):
    profile: Literal["baseline", "load", "spike"]
    label: str = Field("", max_length=128)
    vus: int = Field(10, ge=1, le=500)
    duration_s: int = Field(60, ge=10, le=3600)
    think_ms: int = Field(200, ge=0, le=5000)


class PerformanceTestOut(ORM):
    id: int
    profile: str
    label: str
    status: str
    config: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None
    duration_s: float | None
    max_vus: int | None
    total_requests: int | None
    successful_requests: int | None
    failed_requests: int | None
    avg_latency_ms: float | None
    med_latency_ms: float | None
    p90_latency_ms: float | None
    p95_latency_ms: float | None
    p99_latency_ms: float | None
    max_latency_ms: float | None
    requests_per_sec: float | None
    error_rate: float | None
    error_message: str | None
    timeline: list[Any] | None = None
    log_tail: str | None = None
    live: dict[str, Any] | None = None


# ------------------------------------------------------------------ alerts / agent
class AlertOut(ORM):
    id: int
    created_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    severity: str
    database_name: str
    metric_name: str
    observed_value: float | None
    threshold: float | None
    unit: str
    title: str
    description: str
    query_id: str | None
    pid: int | None
    recommended_action: str
    occurrences: int
    acknowledged: bool
    acknowledged_at: datetime | None
    acknowledged_by: str | None
    email_status: str
    details: dict[str, Any]


class AcknowledgeRequest(BaseModel):
    acknowledged_by: str = Field("dashboard-user", max_length=64)


class InterventionRequest(BaseModel):
    pid: int = Field(..., ge=1)
    action: Literal["cancel", "terminate"] = "cancel"
    dry_run: bool = True
    confirm: str | None = Field(None, max_length=64)


class ThresholdsUpdate(BaseModel):
    values: dict[str, float]


class CheckoutRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    items: int = Field(1, ge=1, le=5)
