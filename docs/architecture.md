# DBGuard architecture

DBGuard reproduces the academic-system incident (FRS registration peak + data-warehouse sync
queries → database degradation) in an isolated lab, and closes the loop:

```
WORKLOAD ↑ → RESOURCE PRESSURE → DEGRADATION → DETECTION → QUERY ANALYSIS → OPTIMIZATION → RECOVERY
```

## Components

```mermaid
flowchart TB
    user([Browser]) --> fe[React frontend<br/>Vite · TypeScript · Tailwind · Recharts<br/>nginx in Docker]
    fe -- REST /api --> api[FastAPI backend<br/>single uvicorn worker]

    subgraph api_internals [Backend process]
      api --> sim[Simulation engine<br/>A spike · B heavy query · C connection pressure]
      api --> qa[Query analyzer<br/>EXPLAIN / ANALYZE · plan rules · index experiment]
      api --> k6r[k6 runner<br/>subprocess, bounded, cancellable]
      api --> smp[Sampler thread<br/>every 5 s → metric_snapshots]
      api --> wl[Workload API<br/>k6 target]
      api --> mx["/metrics<br/>prometheus_client"]
    end

    k6r -- HTTP load --> wl
    sim --> pg[(PostgreSQL 16<br/>dbguard_lab<br/>pg_stat_statements)]
    qa --> pg
    wl --> pg
    smp --> pg

    agent[Monitoring agent<br/>separate process] --> pg
    agent --> alerts[(alerts · slow_query_logs<br/>agent_status)]
    agent --> reports[(incident_reports<br/>follow-up + summary)]
    agent -- SMTP --> mail[Mail server / Mailpit]

    exp[postgres_exporter] --> pg
    prom[Prometheus] -- scrape 5 s --> exp
    prom -- scrape 5 s --> mx
    graf[Grafana<br/>provisioned dashboard] --> prom
    api -- query_range / targets --> prom
```

## Data flow per feature

| Feature | Path |
|---|---|
| Overview KPIs & history | Sampler thread → `pg_stat_activity`, `pg_stat_database`, `pg_settings`, `pg_stat_statements` → `metric_snapshots` → `/api/dashboard/*` |
| Live monitoring | `/api/monitoring/*` → SQL collector (own 3-connection pool, 5 s statement timeout) |
| Prometheus/Grafana | postgres_exporter + API `/metrics` → Prometheus → Grafana dashboard `dbguard-overview`; the UI also reads Prometheus via `/api/monitoring/prometheus/series` |
| Simulations | `/api/simulations/start` → engine threads with their own bounded pools (`application_name = dbguard-sim-<scenario>-<id>`) → `simulation_runs` + 1 s samples in `simulation_metrics` |
| Query analysis | allow-listed template + validated params → `EXPLAIN (FORMAT JSON[, ANALYZE, BUFFERS])` inside `SET TRANSACTION READ ONLY` + `statement_timeout` → `query_analyses` |
| Optimization | drop demo index → ANALYZE → warm-up → N × EXPLAIN ANALYZE → CREATE INDEX → ANALYZE → N × EXPLAIN ANALYZE → `optimization_comparisons` (medians, samples, index-used flag) |
| Performance tests | `/api/performance-tests/start` → `k6 run` subprocess → JSON points (live timeline) + summary export → `performance_tests` |
| Agent | loop every `monitoring_interval_s` → checks → dedup/auto-resolve → `alerts`, `slow_query_logs`, SMTP; heartbeat in `agent_status`; start/stop via `agent_status.enabled` |
| Incident reports | after each agent cycle `IncidentTracker.update(degraded)`: open `ongoing` report → refresh every cycle → `recovered` after 3 healthy cycles → e-mail. Builder reads alerts, metric_snapshots (+10 min baseline), slow_query_logs, overlapping simulation_runs / performance_tests, intervention_logs and applies explicit rules for root cause and recommendations → `incident_reports` (JSON sections + Markdown) |
| Intervention | `/api/interventions` → safety checks → dry-run (default) or `pg_cancel_backend`/`pg_terminate_backend` when enabled + confirmed → `intervention_logs` |

## Database schema (separated by purpose)

* **Business simulation:** `users`, `products`, `transactions`, `transaction_items`
  (`transactions.reference_code` is intentionally unindexed; it is the optimization target).
* **Performance testing:** `simulation_runs`, `simulation_metrics`, `performance_tests`,
  `query_analyses`, `optimization_comparisons`.
* **Monitoring & incidents:** `metric_snapshots`, `slow_query_logs`, `alerts`, `incident_reports`, `agent_status`,
  `intervention_logs`, `app_settings`.

Alembic migrations: `0001_initial_schema` (all core tables) and `0002_incident_reports`.
`python -m app.database.seed --scale small|medium|large` generates the dataset in-database with
`generate_series` (deterministic seed).

## Key design decisions

* **Agent as its own process.** The detection loop never blocks API requests and keeps running
  when the API is saturated. Start/stop is a flag in `agent_status`, so the API and agent
  coordinate through the database (no extra message broker).
* **Dedicated monitoring pool.** The collector has its own small pool with a 5 s timeout, so
  monitoring still reports (and reports failures honestly) while simulations exhaust other pools.
* **UNKNOWN is a state.** If the latest sample is missing or older than 30 s, health is
  `UNKNOWN`, never `HEALTHY`. If the database is unreachable it is `CRITICAL`.
* **Bounded everything.** Virtual users, heavy-query concurrency, extra connections, simulation
  duration, k6 VUs and duration all have hard limits (configurable in Settings). Scenario C and
  the spike pool never take the last `superuser_reserved_connections + 8` slots.
* **No arbitrary SQL.** Only allow-listed templates; parameters are typed and range-checked and
  passed as bind parameters; EXPLAIN ANALYZE runs inside a READ ONLY transaction.
* **Literal masking.** Query text shown in the UI, alerts or e-mails has string/number literals
  replaced with `?`.
* **Single uvicorn worker.** Simulation and k6 state lives in-process. Runs left `running` after a
  restart are marked `failed` on startup.
* **Alert deduplication.** Slow-query alerts are keyed by normalized query (`query_id`), so 50
  sessions running the same slow statement produce one alert with a session count. Every
  individual session is still written to `slow_query_logs`. Escalations bypass the e-mail cooldown.
* **`pg_stat_statements.track = top`.** With `all`, the same `queryid` appears twice
  (top-level and nested) and postgres_exporter v0.15 fails the entire scrape with HTTP 500.

## Least-privilege roles

| Role | Privileges | Used by |
|---|---|---|
| `dbguard` (app) | owner of lab DB objects; `pg_monitor` (and `pg_signal_backend` locally) | API, agent, simulations |
| `dbguard_exporter` | `pg_monitor`, `CONNECT` | postgres_exporter |

In Docker, `POSTGRES_USER` is the container's bootstrap superuser. For a shared server, create
`dbguard` as a non-superuser with `pg_monitor`, as the native setup used for testing did.
