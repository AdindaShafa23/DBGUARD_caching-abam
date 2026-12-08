# Testing & measured results

All numbers below were **measured** on the development lab (2 vCPU, 7 GB RAM, PostgreSQL 16.15,
`medium` dataset: 20,000 users, 1,000 products, 400,000 transactions, 1,000,000 items). They will
differ on your hardware; rerun `scripts/run_experiment.py` to produce your own.

## Automated tests

| Suite | Command | Result |
|---|---|---|
| Backend unit (masking, percentiles, error classes, template validation, health states, plan rules, incident report rules) | `cd backend && pytest tests/test_units.py` | 8 passed |
| Backend integration (API ↔ real PostgreSQL) | `cd backend && pytest tests/test_api.py` | 21 passed |
| Frontend (navigation, DB indicator, error/empty states, simulation controls, render-error containment, incident report view & generation) | `cd frontend && npm test` | 11 passed |

Integration tests cover: health; DB connectivity, migration version and seed; statistics access;
overview KPIs (max_connections cross-checked against `SHOW max_connections`); history; all
monitoring endpoints; simulation validation (unknown scenario, limits, ramp ≥ duration, unknown
template, 404s, 409 on a second concurrent run of the same scenario); each scenario running and
persisting results; stopping a run; EXPLAIN ANALYZE, plan retrieval and history; the
optimization experiment (index used, faster); the agent detecting a slow query, storing an alert
and a slow-query log, acknowledgement; intervention eligibility (simulation session eligible,
dry-run only; a non-simulation session refused and left alive); settings validation; workload
endpoints, including rejection of an injection-style reference; k6 request validation.

The integration tests need a migrated and seeded database (`DATABASE_URL`) and are safe to rerun.

## Integration checks performed manually

| Check | How | Outcome |
|---|---|---|
| Exporter → Prometheus | `/api/monitoring/prometheus` target list | `postgres_exporter`, `dbguard_api`, `prometheus` all `up` |
| Prometheus → Grafana | every PromQL expression in `monitoring/grafana/dashboards/dbguard-overview.json` executed against Prometheus | 23/23 queries return data |
| Agent → PostgreSQL → alerts | simulations A, B, C | slow-query, lock-wait, deadlock, connection-utilization, cache-hit alerts created, deduplicated, auto-resolved |
| E-mail | local SMTP sink (aiosmtpd; Mailpit in Docker) | alert e-mail delivered with severity, metric, observed/threshold, masked query, recommended action |
| Intervention | Scenario C session, `INTERVENTION_ENABLED=true` | wrong confirmation refused; `pg_cancel_backend` cancelled the query (`QueryCanceled` recorded), session stayed connected |
| Database outage | `pg_ctl stop` for ~20 s | `/api/health` → 503; Overview shows **DOWN / CRITICAL**, other KPIs **UNKNOWN**; Prometheus `pg_up = 0`; agent buffered a CRITICAL availability alert, e-mailed it, persisted it after recovery and auto-resolved it |
| Restart safety | API restarted during a run | run marked `failed: Interrupted: API process restarted` |

## Automatic incident report (end-to-end)

Scenario A with 60 virtual users + warehouse sync for 40 s, agent with SMTP sink:

| Agent cycle | Report state |
|---|---|
| first degraded cycle | report #2 opened, `ongoing` |
| cycles 2–4 (degraded) | refreshed (follow-ups 2–4) |
| cycles 5–7 (healthy) | healthy checks 1 → 3, then `recovered`, summary e-mailed |

Generated content (measured): 3 critical alerts, peak 67 of 100 connections, 100 slow-query
sessions in one pattern (`UPDATE products … RETURNING price`, up to 28.0 s, waiting on
`Lock/transactionid`), 55 deadlocks, simulation p95 1.97 s / p99 14.33 s, warehouse sync run 42×
(last 761 ms), statement mean time 42.9 ms before → 497.8 ms peak, recovered after 31 s. Root
causes: concurrent-user spike, warehouse sync running concurrently, lock contention, lock-bound
query. Bug found and fixed while testing: slow queries are logged a few seconds before the alerts
are stored, so the incident start now uses the earliest evidence.

## Performance experiment (k6 → workload API → PostgreSQL)

`python3 scripts/run_experiment.py --vus 60 --duration 60`, think time 100 ms, request mix: 50%
order history, 30% payment-reference lookup, 15% catalog, 5% checkout.

| Test | Requests | Req/s | Avg | p95 | p99 | Errors |
|---|---|---|---|---|---|---|
| Baseline (10 VUs) | 5,075 | 84.4 | 16.7 ms | 52.7 ms | 78.3 ms | 0.00% |
| Load (ramp to 60 VUs), before index | 8,281 | 137.8 | 157.4 ms | 376.3 ms | 466.3 ms | 0.00% |
| Spike (6 → 60 VUs), before index | 5,303 | 96.3 | 164.9 ms | 442.6 ms | 549.1 ms | 0.00% |
| **Spike (6 → 60 VUs), after index** | 11,403 | 206.8 | 23.4 ms | 84.8 ms | 140.0 ms | 0.00% |

Optimization step in between (`reference_lookup_index`, 7 runs per side, median):
`SELECT … FROM transactions JOIN users … WHERE reference_code = $1` went from **16.27 ms**
(parallel sequential scan removing ~133k rows per worker) to **0.022 ms** (index scan on
`idx_demo_transactions_reference_code`); the after-plan confirms the index is used.

On the same spike profile, after the index, p95 fell from 442.6 ms to 84.8 ms (−81%) and
throughput rose from 96 to 207 req/s. The gain comes from removing the full scan from 30% of
requests, which also freed CPU for the other endpoints.

The second case, `failed_window_index` (status + created_at), improved only about 8% (15.6 →
14.4 ms). The index is used, but the filter is not selective enough for a large gain. The tool
reports this instead of inflating it.

## Degradation reproduced (Simulation Lab)

| Run | Configuration | Observed |
|---|---|---|
| Concurrent spike | 50 VUs, mixed, + heavy query + 20 active connections in parallel | p95 2.0 s, p99 7.5 s, 48 `DeadlockDetected`, 80% connection utilization, 49 sessions waiting on locks → health **CRITICAL** |
| Concurrent spike + warehouse sync | 60 VUs, mixed, `background_sync=true` | 5-second-window p95 reached **10.7 s**, 58 sessions waiting on locks, deadlocks on hot `products` rows |
| Heavy query | `revenue_by_category_month` + `top_customers`, concurrency 2 | avg 692 ms, p95 1.42 s; EXPLAIN shows hash joins over seq scans and a sort spilling to disk |
| Connection pressure | 20 × `pg_sleep(3)` | utilization 80%; agent raised slow-query alert, e-mail sent |

The deadlocks are genuine: the checkout transaction updates up to three hot product rows in
random order, the same mistake an application can make under a registration peak. The agent's
recommended action (consistent lock ordering, short transactions) addresses it.

## Not covered by automated tests
* Grafana itself was not started in the development sandbox: its download host was blocked. The
  dashboard JSON and datasource provisioning are validated by executing every panel query
  against the running Prometheus. In Docker Compose, Grafana loads them automatically.
* `docker compose up` could not be executed in the sandbox (Docker Hub blocked). The compose file
  passes `docker compose config`; every service was run natively with the same configuration.
