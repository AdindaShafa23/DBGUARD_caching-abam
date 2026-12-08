# DBGuard REST API

Interactive OpenAPI docs: **http://localhost:8000/docs** (Swagger UI) and `/openapi.json`.
All endpoints return JSON. Errors use `{"detail": "..."}` with meaningful status codes:
`404` unknown resource, `409` conflicting state (already running / not running), `422` validation,
`503` database, Prometheus or k6 unavailable.

## Health
| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | API, database (latency), sampler, agent heartbeat, Prometheus reachability. **503** when the DB is down |
| GET | `/api/health/live` | Liveness only (container health check) |

## Dashboard
| GET | `/api/dashboard/overview` | Health status + reasons, 8 KPIs (value, unit, status, description, 10-min trend), recent incidents, agent state |
|---|---|---|
| GET | `/api/dashboard/history?minutes=15..1440` | Time-bucketed snapshots (connections, TPS, rollback %, cache hit, mean query time, slow queries, lock waits) |

## Monitoring
| GET | `/api/monitoring/connections` | total/active/idle/idle-in-tx/waiting, utilization, by application |
|---|---|---|
| GET | `/api/monitoring/queries` | running queries (masked), slow ones, `pg_stat_statements` top list, recent slow log |
| GET | `/api/monitoring/locks` | blocked & blocking sessions, lock modes, wait events |
| GET | `/api/monitoring/database` | version, uptime, size, `pg_stat_database` counters, table stats, metric source map |
| GET | `/api/monitoring/prometheus` | Prometheus reachability + scrape target health, Grafana URL |
| GET | `/api/monitoring/prometheus/series?key=&minutes=` | allow-listed PromQL range queries (`exporter_connections`, `exporter_tps`, `exporter_cache_hit`, `sim_ops_rate`, `sim_latency_p95`) |

## Simulations
| GET | `/api/simulations?scenario=&limit=` | Run history (with `live` block while running) |
|---|---|---|
| GET | `/api/simulations/catalog` | Scenario descriptions + heavy query templates |
| POST | `/api/simulations/start` | Start a run (201). Body below |
| POST | `/api/simulations/{id}/stop` | Stop workers, cancel in-flight queries (409 if not running) |
| GET | `/api/simulations/{id}` | Run summary |
| GET | `/api/simulations/{id}/results` | Summary + 1-second metric samples |

```jsonc
// Scenario A
{"scenario": "concurrent_spike", "label": "FRS peak",
 "config": {"virtual_users": 50, "ramp_up_s": 10, "duration_s": 60, "requests_per_user": 0,
            "workload_type": "mixed", "think_time_ms": 50, "background_sync": true}}
// Scenario B
{"scenario": "heavy_query",
 "config": {"template_ids": ["revenue_by_category_month", "top_customers"], "params": {"revenue_by_category_month": {"days": 365}},
            "concurrency": 2, "duration_s": 60, "iterations": 0, "capture_plans": true}}
// Scenario C   mode: idle | active | idle_in_transaction | lock_contention
{"scenario": "connection_pressure",
 "config": {"connections": 40, "mode": "active", "ramp_up_s": 5, "duration_s": 60, "sleep_s": 3, "hold_s": 3}}
```

## Queries
| GET | `/api/queries/templates` | Allow-listed templates with typed parameters |
|---|---|---|
| GET | `/api/queries/slow` | Agent slow-query log + `pg_stat_statements` top statements |
| GET | `/api/queries/history` | Past analyses (without plans) |
| POST | `/api/queries/analyze` | `{"template_id", "params", "analyze": true}` → plan summary, node tree, recommendations |
| GET | `/api/queries/{id}/plan` | Full plan JSON + SQL of an analysis |
| GET | `/api/queries/indexes?table=` | Indexes, scans, sizes |
| GET | `/api/queries/optimizations` | Cases (index present?) + past comparisons |
| POST | `/api/queries/optimizations/run` | `{"case_id": "reference_lookup_index", "samples": 5, "keep_index": true}` |
| GET | `/api/queries/optimizations/{id}` | Comparison with both plans |
| POST | `/api/queries/optimizations/{case_id}/reset` | Drop the demo index |

## Performance tests (k6)
| POST | `/api/performance-tests/start` | `{"profile": "baseline|load|spike", "vus": 50, "duration_s": 60, "think_ms": 200, "label": ""}` |
|---|---|---|
| POST | `/api/performance-tests/{id}/stop` | SIGINT to k6 (partial summary is kept) |
| GET | `/api/performance-tests` | History |
| GET | `/api/performance-tests/{id}` | Summary + per-second timeline + k6 log tail |
| GET | `/api/performance-tests/compare?ids=3,5,8` | Side-by-side metrics + % delta vs the first id |
| GET | `/api/performance-tests/profiles` | Profile descriptions, k6 availability, running id |

## Alerts, agent, intervention
| GET | `/api/alerts?status=open|resolved|all&severity=&acknowledged=` | Alert list |
|---|---|---|
| GET | `/api/alerts/summary` | Open unacknowledged counts by severity |
| GET | `/api/alerts/{id}` | Alert detail |
| POST | `/api/alerts/{id}/acknowledge` | `{"acknowledged_by": "name"}` |
| GET | `/api/agent/status` | Process alive, enabled, last run/success, error log, e-mail configured |
| POST | `/api/agent/start` / `/api/agent/stop` | Toggle the agent (the process keeps its heartbeat) |
| POST | `/api/agent/run-once` | Run one detection cycle synchronously |
| POST | `/api/interventions` | `{"pid", "action": "cancel|terminate", "dry_run": true, "confirm": "cancel <pid>"}` |
| GET | `/api/interventions` | Intervention log |

## Incident summary reports
| GET | `/api/reports?status=ongoing|recovered|window&limit=` | Reports (summary only) |
|---|---|---|
| GET | `/api/reports/{id}` | Full report: summary, root causes, impact, problem queries/connections, workloads, automated response, recovery, recommendations, timeline, markdown |
| GET | `/api/reports/{id}/markdown` | Download as `.md` |
| POST | `/api/reports/generate` | `{"minutes": 30}` or `{"start": "...", "end": "..."}` → report for a time window (201) |
| POST | `/api/reports/{id}/email` | E-mail the summary (409 if SMTP not configured) |

The agent creates `auto` reports itself: opened on the first WARNING/CRITICAL cycle (`ongoing`),
refreshed every cycle, closed as `recovered` after 3 consecutive healthy cycles, then e-mailed.

## Settings
| GET | `/api/settings` | Thresholds, bounds, environment (no secrets) |
|---|---|---|
| PUT | `/api/settings/thresholds` | `{"values": {"slow_query_warning_s": 2, ...}}` (validated ranges and ordering) |

## Workload (k6 target)
`GET /api/workload/users/{id}/orders`, `GET /api/workload/transactions/lookup?reference=`,
`GET /api/workload/catalog?category=`, `POST /api/workload/checkout`.

## Prometheus metrics exposed by the API (`/metrics`)
`dbguard_simulation_running`, `dbguard_simulation_active_workers`, `dbguard_simulation_operations_total`,
`dbguard_simulation_operation_seconds` (histogram), `dbguard_simulation_held_connections`, `dbguard_db_up`,
`dbguard_db_probe_latency_ms`, `dbguard_slow_queries_active`, `dbguard_avg_query_duration_ms`,
`dbguard_health_state`, `dbguard_alerts_open`, `dbguard_workload_requests_total`.
