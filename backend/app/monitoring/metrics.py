"""Prometheus metrics exposed by the API at /metrics (scraped by Prometheus)."""
from prometheus_client import Counter, Gauge, Histogram

SIM_RUNNING = Gauge("dbguard_simulation_running", "1 while a simulation scenario is running", ["scenario"])
SIM_WORKERS = Gauge("dbguard_simulation_active_workers", "Active simulation workers", ["scenario"])
SIM_OPS = Counter("dbguard_simulation_operations_total", "Simulation operations", ["scenario", "result"])
SIM_LATENCY = Histogram(
    "dbguard_simulation_operation_seconds", "Latency of simulation DB operations", ["scenario"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
SIM_HELD_CONNECTIONS = Gauge("dbguard_simulation_held_connections",
                             "Connections currently held by the connection-pressure scenario")
DB_UP = Gauge("dbguard_db_up", "1 if the API sampler can reach PostgreSQL")
DB_PROBE_MS = Gauge("dbguard_db_probe_latency_ms", "Latency of SELECT 1 from the API sampler")
DB_SLOW_QUERIES = Gauge("dbguard_slow_queries_active", "Active queries above the warning threshold")
DB_AVG_QUERY_MS = Gauge("dbguard_avg_query_duration_ms",
                        "Mean statement execution time over the last sample (pg_stat_statements)")
HEALTH = Gauge("dbguard_health_state", "0=unknown 1=healthy 2=warning 3=critical")
ALERTS_OPEN = Gauge("dbguard_alerts_open", "Unresolved, unacknowledged alerts", ["severity"])
WORKLOAD_REQS = Counter("dbguard_workload_requests_total", "Workload API requests (k6 target)",
                        ["endpoint", "status"])
