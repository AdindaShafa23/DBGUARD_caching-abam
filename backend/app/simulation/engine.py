"""Simulation engine: runs bounded, cancellable workloads against the experimental database.

Scenarios
  A. concurrent_spike    - N virtual users (threads) issuing app-like SELECT/INSERT/UPDATE traffic
                           through a bounded SQLAlchemy pool, with ramp-up and optional background
                           "warehouse sync" query (the original incident's second cause).
  B. heavy_query         - repeated execution of allow-listed heavy SELECT templates with bounded
                           concurrency, statement_timeout and captured EXPLAIN plans.
  C. connection_pressure - opens a bounded number of extra connections (idle / active /
                           idle-in-transaction / lock-contention) and probes new-connection latency.

Every run is persisted in simulation_runs, with 1-second samples in simulation_metrics.
"""
from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
from datetime import datetime, timezone
from typing import Any

import psycopg
from sqlalchemy import text

from app.core.config import get_settings
from app.core.logging import log_event
from app.database.session import make_engine, session_scope
from app.models import SimulationMetric, SimulationRun
from app.monitoring import collector
from app.monitoring import metrics as pm
from app.services.query_templates import get_template
from app.services.settings_service import get_thresholds
from app.simulation.stats import RunStats

log = logging.getLogger("dbguard.simulation")
settings = get_settings()

SCENARIOS = ("concurrent_spike", "heavy_query", "connection_pressure")
MAX_PARALLEL_RUNS = 3
SAFETY_MARGIN_CONNECTIONS = 8   # always leave room for monitoring/admin sessions


class SimulationError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def available_connection_slots() -> tuple[int, dict]:
    info = collector.database_info()
    conn = collector.connection_stats()
    free = (info["max_connections"] - info["reserved_connections"] - conn["total"]
            - SAFETY_MARGIN_CONNECTIONS)
    return max(0, free), {"max_connections": info["max_connections"],
                          "reserved": info["reserved_connections"], "in_use": conn["total"]}


class BaseRun:
    scenario = "base"

    def __init__(self, run_id: int, config: dict[str, Any]) -> None:
        self.run_id = run_id
        self.config = config
        self.stats = RunStats()
        self.stop_event = threading.Event()
        self.result: dict[str, Any] = {}
        self.status = "running"
        self.error_message: str | None = None
        self.peak_db_connections = 0
        self.probe_latency_ms: float | None = None
        self._inflight: dict[int, Any] = {}       # thread id -> psycopg connection (for cancel)
        self._inflight_lock = threading.Lock()
        self.threads: list[threading.Thread] = []
        self.deadline = time.monotonic() + config["duration_s"]
        self.stopped_by_user = False

    # ---- helpers
    @property
    def app_name(self) -> str:
        return f"dbguard-sim-{self.scenario}-{self.run_id}"

    def should_stop(self) -> bool:
        return self.stop_event.is_set() or time.monotonic() >= self.deadline

    def register(self, raw_conn) -> None:
        with self._inflight_lock:
            self._inflight[threading.get_ident()] = raw_conn

    def unregister(self) -> None:
        with self._inflight_lock:
            self._inflight.pop(threading.get_ident(), None)

    def cancel_inflight(self) -> int:
        n = 0
        with self._inflight_lock:
            conns = list(self._inflight.values())
        for c in conns:
            try:
                c.cancel()
                n += 1
            except Exception:  # noqa: BLE001
                pass
        return n

    def timed(self, fn) -> None:
        t0 = time.perf_counter()
        try:
            fn()
            ms = (time.perf_counter() - t0) * 1000
            self.stats.record(ms, True)
            pm.SIM_OPS.labels(self.scenario, "success").inc()
            pm.SIM_LATENCY.labels(self.scenario).observe(ms / 1000)
        except Exception as exc:  # noqa: BLE001
            ms = (time.perf_counter() - t0) * 1000
            if self.stop_event.is_set():
                return  # cancellation caused by stop, not a workload failure
            self.stats.record(ms, False, exc)
            pm.SIM_OPS.labels(self.scenario, "error").inc()

    def sleep(self, seconds: float) -> None:
        self.stop_event.wait(max(0.0, min(seconds, self.deadline - time.monotonic())))

    # ---- lifecycle (overridden)
    def run(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def cleanup(self) -> None:
        pass


# ======================================================== Scenario A
class ConcurrentSpikeRun(BaseRun):
    scenario = "concurrent_spike"
    HOT_PRODUCTS = 20

    def run(self) -> None:
        cfg = self.config
        vus = cfg["virtual_users"]
        free, cinfo = available_connection_slots()
        pool = max(1, min(vus, free))
        self.result.update({"pool_size": pool, "connection_info": cinfo,
                            "note": None if pool == vus else
                            f"Pool capped at {pool} connections (database headroom); "
                            f"{vus - pool} virtual users queue for a pooled connection."})
        self.engine = make_engine(self.app_name, pool_size=pool, max_overflow=0, pool_timeout=10,
                                  statement_timeout_ms=get_thresholds()["statement_timeout_ms"])
        with self.engine.connect() as c:
            bounds = c.execute(text("SELECT (SELECT max(id) FROM users), (SELECT max(id) FROM transactions),"
                                    " (SELECT max(id) FROM products)")).one()
        self.max_user, self.max_tx, self.max_product = (bounds[0] or 1, bounds[1] or 1, bounds[2] or 1)
        if cfg.get("background_sync"):
            t = threading.Thread(target=self._warehouse_sync, daemon=True, name=f"sim{self.run_id}-sync")
            t.start()
            self.threads.append(t)
        ramp = cfg["ramp_up_s"]
        for i in range(vus):
            if self.should_stop():
                break
            t = threading.Thread(target=self._worker, args=(i,), daemon=True, name=f"sim{self.run_id}-vu{i}")
            t.start()
            self.threads.append(t)
            if ramp > 0 and vus > 1:
                self.sleep(ramp / vus)

    def _worker(self, idx: int) -> None:
        self.stats.worker_delta(1)
        pm.SIM_WORKERS.labels(self.scenario).inc()
        rng = random.Random(self.run_id * 10_000 + idx)
        done = 0
        limit = self.config["requests_per_user"]
        think = self.config["think_time_ms"] / 1000
        try:
            while not self.should_stop() and (limit == 0 or done < limit):
                op = self._pick(rng)
                self.timed(lambda: self._execute(op, rng))
                done += 1
                if think:
                    self.sleep(think * rng.uniform(0.5, 1.5))
        finally:
            self.unregister()
            self.stats.worker_delta(-1)
            pm.SIM_WORKERS.labels(self.scenario).dec()

    def _pick(self, rng: random.Random) -> str:
        wt = self.config["workload_type"]
        if wt != "mixed":
            return wt
        r = rng.random()
        return "select" if r < 0.7 else ("insert" if r < 0.9 else "update")

    def _execute(self, op: str, rng: random.Random) -> None:
        with self.engine.connect() as conn:
            self.register(conn.connection.driver_connection)
            if op == "select":
                kind = rng.random()
                if kind < 0.5:
                    conn.execute(text("""
                        SELECT t.id, t.reference_code, t.status, t.total_amount, t.created_at,
                               count(i.id) AS items
                        FROM transactions t JOIN transaction_items i ON i.transaction_id = t.id
                        WHERE t.user_id = :uid GROUP BY t.id ORDER BY t.created_at DESC LIMIT 20
                    """), {"uid": rng.randint(1, self.max_user)}).all()
                elif kind < 0.8:
                    # payment-status lookup by reference (unindexed by default)
                    ref = "TRX-" + hashlib.md5(str(rng.randint(1, self.max_tx)).encode()).hexdigest()[:12].upper()
                    conn.execute(text("SELECT id, status, total_amount FROM transactions "
                                      "WHERE reference_code = :r"), {"r": ref}).all()
                else:
                    conn.execute(text("SELECT id, sku, name, price, stock FROM products "
                                      "WHERE category = :c ORDER BY price LIMIT 50"),
                                 {"c": rng.choice(["Books", "Electronics", "Software", "Courseware"])}).all()
            elif op == "insert":
                with conn.begin():
                    tx_id = conn.execute(text("""
                        INSERT INTO transactions (user_id, reference_code, status, channel, total_amount)
                        VALUES (:u, 'SIM-' || upper(substr(md5(random()::text), 1, 12)), 'PENDING', 'sim', 0)
                        RETURNING id"""), {"u": rng.randint(1, self.max_user)}).scalar_one()
                    total = 0.0
                    for _ in range(rng.randint(1, 3)):
                        pid = rng.randint(1, min(self.HOT_PRODUCTS, self.max_product))
                        qty = rng.randint(1, 3)
                        price = conn.execute(text(
                            "UPDATE products SET stock = stock - :q WHERE id = :p RETURNING price"),
                            {"q": qty, "p": pid}).scalar_one()
                        conn.execute(text("INSERT INTO transaction_items (transaction_id, product_id, "
                                          "quantity, unit_price) VALUES (:t, :p, :q, :pr)"),
                                     {"t": tx_id, "p": pid, "q": qty, "pr": price})
                        total += float(price) * qty
                    conn.execute(text("UPDATE transactions SET total_amount = :a WHERE id = :t"),
                                 {"a": total, "t": tx_id})
            else:  # update
                with conn.begin():
                    conn.execute(text("UPDATE transactions SET status = :s, updated_at = now() WHERE id = :id"),
                                 {"s": rng.choice(["PAID", "PENDING", "REFUNDED"]),
                                  "id": rng.randint(1, self.max_tx)})
            self.unregister()

    def _warehouse_sync(self) -> None:
        tpl = get_template("revenue_by_category_month")
        params = tpl.bind({"days": 365})
        n = 0
        while not self.should_stop():
            try:
                with self.engine.connect() as conn:
                    self.register(conn.connection.driver_connection)
                    t0 = time.perf_counter()
                    conn.execute(text(tpl.sql), params).all()
                    n += 1
                    self.result["warehouse_sync_runs"] = n
                    self.result["warehouse_sync_last_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            except Exception as exc:  # noqa: BLE001
                if not self.stop_event.is_set():
                    self.result["warehouse_sync_error"] = str(exc).splitlines()[0][:200]
            finally:
                self.unregister()

    def cleanup(self) -> None:
        eng = getattr(self, "engine", None)
        if eng is not None:
            eng.dispose()


# ======================================================== Scenario B
class HeavyQueryRun(BaseRun):
    scenario = "heavy_query"

    def run(self) -> None:
        from app.services.query_analyzer import analyze  # local import: avoid cycle
        cfg = self.config
        self.templates = [(get_template(t), get_template(t).bind(cfg.get("params", {}).get(t)))
                          for t in cfg["template_ids"]]
        free, cinfo = available_connection_slots()
        conc = max(1, min(cfg["concurrency"], free))
        self.engine = make_engine(self.app_name, pool_size=conc, max_overflow=0, pool_timeout=15,
                                  statement_timeout_ms=get_thresholds()["statement_timeout_ms"])
        self.per_template: dict[str, dict[str, Any]] = {
            t.id: {"count": 0, "errors": 0, "total_ms": 0.0, "max_ms": 0.0, "rows": None}
            for t, _ in self.templates}
        self.result.update({"concurrency": conc, "connection_info": cinfo, "plans": {}})
        # Capture EXPLAIN ANALYZE once per template (read-only, timeout-bounded).
        if cfg.get("capture_plans", True):
            for tpl, params in self.templates:
                if self.should_stop():
                    break
                try:
                    a = analyze(tpl.id, params, run_analyze=True, context="simulation")
                    self.result["plans"][tpl.id] = {
                        "analysis_id": a["id"], "execution_ms": a["execution_ms"],
                        "total_cost": a["total_cost"], "rows": a["rows_returned"],
                        "node_types": a["summary"].get("node_types", [])}
                except Exception as exc:  # noqa: BLE001
                    self.result["plans"][tpl.id] = {"error": str(exc)[:200]}
        self.lock = threading.Lock()
        for i in range(conc):
            t = threading.Thread(target=self._worker, args=(i,), daemon=True, name=f"sim{self.run_id}-hq{i}")
            t.start()
            self.threads.append(t)

    def _worker(self, idx: int) -> None:
        self.stats.worker_delta(1)
        pm.SIM_WORKERS.labels(self.scenario).inc()
        i = idx
        try:
            while not self.should_stop():
                if self.config["iterations"] and self.stats.ops >= self.config["iterations"]:
                    break
                tpl, params = self.templates[i % len(self.templates)]
                i += 1
                rows_holder: list[int] = []

                def q():
                    with self.engine.connect() as conn:
                        self.register(conn.connection.driver_connection)
                        try:
                            rows_holder.append(len(conn.execute(text(tpl.sql), params).all()))
                        finally:
                            self.unregister()
                t0 = time.perf_counter()
                before_fail = self.stats.failed
                self.timed(q)
                ms = (time.perf_counter() - t0) * 1000
                with self.lock:
                    s = self.per_template[tpl.id]
                    if self.stats.failed > before_fail:
                        s["errors"] += 1
                    elif rows_holder:
                        s["count"] += 1
                        s["total_ms"] += ms
                        s["max_ms"] = max(s["max_ms"], ms)
                        s["rows"] = rows_holder[0]
        finally:
            self.stats.worker_delta(-1)
            pm.SIM_WORKERS.labels(self.scenario).dec()

    def cleanup(self) -> None:
        if hasattr(self, "per_template"):
            self.result["per_template"] = {
                k: {**v, "avg_ms": round(v["total_ms"] / v["count"], 2) if v["count"] else None,
                    "total_ms": round(v["total_ms"], 2), "max_ms": round(v["max_ms"], 2)}
                for k, v in self.per_template.items()}
        eng = getattr(self, "engine", None)
        if eng is not None:
            eng.dispose()


# ======================================================== Scenario C
class ConnectionPressureRun(BaseRun):
    scenario = "connection_pressure"

    def run(self) -> None:
        cfg = self.config
        free, cinfo = available_connection_slots()
        target = min(cfg["connections"], free)
        self.result.update({"requested": cfg["connections"], "target": target, "connection_info": cinfo,
                            "mode": cfg["mode"], "opened": 0, "open_failures": 0,
                            "note": None if target == cfg["connections"] else
                            f"Clamped to {target}: keeping {SAFETY_MARGIN_CONNECTIONS} connections "
                            "plus superuser-reserved slots free so monitoring keeps working."})
        self.conns: list[psycopg.Connection] = []
        self.conns_lock = threading.Lock()
        probe = threading.Thread(target=self._probe, daemon=True, name=f"sim{self.run_id}-probe")
        probe.start()
        self.threads.append(probe)
        ramp = cfg["ramp_up_s"]
        for i in range(target):
            if self.should_stop():
                break
            t = threading.Thread(target=self._holder, args=(i,), daemon=True, name=f"sim{self.run_id}-c{i}")
            t.start()
            self.threads.append(t)
            if ramp > 0 and target > 1:
                self.sleep(ramp / target)

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(settings.psycopg_dsn, application_name=self.app_name, connect_timeout=5,
                               autocommit=True,
                               options=f"-c statement_timeout={get_thresholds()['statement_timeout_ms']}"
                                       f" -c lock_timeout={int(self.config['hold_s'] * 1000 + 15000)}")

    def _holder(self, idx: int) -> None:
        mode = self.config["mode"]
        t0 = time.perf_counter()
        try:
            conn = self._connect()
        except Exception as exc:  # noqa: BLE001
            self.stats.record((time.perf_counter() - t0) * 1000, False, exc)
            self.result["open_failures"] += 1
            return
        self.stats.record((time.perf_counter() - t0) * 1000, True)  # connection acquisition latency
        pm.SIM_OPS.labels(self.scenario, "success").inc()
        with self.conns_lock:
            self.conns.append(conn)
            self.result["opened"] += 1
        pm.SIM_HELD_CONNECTIONS.inc()
        self.stats.worker_delta(1)
        self.register(conn)
        try:
            if mode == "idle":
                while not self.should_stop():
                    self.sleep(1)
            elif mode == "active":
                while not self.should_stop():
                    d = min(self.config["sleep_s"], max(0.1, self.deadline - time.monotonic()))
                    self.timed(lambda: conn.execute("SELECT pg_sleep(%s)", (d,)))
            elif mode == "idle_in_transaction":
                conn.execute("BEGIN")
                conn.execute("SELECT count(*) FROM products")
                while not self.should_stop():
                    self.sleep(1)
                conn.execute("ROLLBACK")
            elif mode == "lock_contention":
                # All sessions update the same hot row and hold the lock for hold_s seconds,
                # so the others queue behind it (visible as Lock waits / blocked sessions).
                while not self.should_stop():
                    def tx():
                        conn.execute("BEGIN")
                        try:
                            conn.execute("UPDATE products SET stock = stock WHERE id = 1")
                            self.sleep(self.config["hold_s"])
                        finally:
                            conn.execute("ROLLBACK")
                    self.timed(tx)
        except Exception as exc:  # noqa: BLE001
            if not self.stop_event.is_set():
                self.stats.record(0, False, exc)
        finally:
            self.unregister()
            self.stats.worker_delta(-1)
            pm.SIM_HELD_CONNECTIONS.dec()

    def _probe(self) -> None:
        """Measures new-connection + SELECT 1 latency every second while pressure is applied."""
        samples = []
        while not self.should_stop():
            t0 = time.perf_counter()
            try:
                with psycopg.connect(settings.psycopg_dsn, application_name=f"{self.app_name}-probe",
                                     connect_timeout=5) as c:
                    c.execute("SELECT 1")
                self.probe_latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                samples.append(self.probe_latency_ms)
            except Exception as exc:  # noqa: BLE001
                self.probe_latency_ms = None
                self.result["probe_failures"] = self.result.get("probe_failures", 0) + 1
                self.result["probe_last_error"] = str(exc).splitlines()[0][:200]
            self.result["probe_avg_ms"] = round(sum(samples) / len(samples), 2) if samples else None
            self.result["probe_max_ms"] = max(samples) if samples else None
            self.sleep(1)

    def cleanup(self) -> None:
        for c in getattr(self, "conns", []):
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


RUN_CLASSES = {"concurrent_spike": ConcurrentSpikeRun, "heavy_query": HeavyQueryRun,
               "connection_pressure": ConnectionPressureRun}


# ======================================================== manager
class SimulationManager:
    def __init__(self) -> None:
        self.active: dict[int, BaseRun] = {}
        self._lock = threading.Lock()

    def validate(self, scenario: str, cfg: dict[str, Any]) -> dict[str, Any]:
        thr = get_thresholds()
        if scenario not in SCENARIOS:
            raise SimulationError(f"Unknown scenario '{scenario}'")
        if cfg["duration_s"] > thr["max_simulation_duration_s"]:
            raise SimulationError(f"duration_s exceeds the configured limit "
                                  f"({thr['max_simulation_duration_s']}s)")
        if scenario == "concurrent_spike" and cfg["virtual_users"] > thr["max_virtual_users"]:
            raise SimulationError(f"virtual_users exceeds the configured limit ({thr['max_virtual_users']})")
        if scenario == "concurrent_spike" and cfg["ramp_up_s"] >= cfg["duration_s"]:
            raise SimulationError("ramp_up_s must be shorter than duration_s")
        if scenario == "heavy_query":
            if cfg["concurrency"] > min(20, thr["max_virtual_users"]):
                raise SimulationError("concurrency exceeds the limit (20)")
            for t in cfg["template_ids"]:
                get_template(t).bind((cfg.get("params") or {}).get(t))
        if scenario == "connection_pressure" and cfg["connections"] > thr["max_connection_pressure"]:
            raise SimulationError(f"connections exceeds the configured limit ({thr['max_connection_pressure']})")
        return cfg

    def start(self, scenario: str, label: str, cfg: dict[str, Any]) -> int:
        self.validate(scenario, cfg)
        with self._lock:
            if len(self.active) >= MAX_PARALLEL_RUNS:
                raise SimulationError(f"At most {MAX_PARALLEL_RUNS} simulations may run at once")
            if any(r.scenario == scenario for r in self.active.values()):
                raise SimulationError(f"A '{scenario}' simulation is already running")
            with session_scope() as db:
                row = SimulationRun(scenario=scenario, label=label or "", status="running", config=cfg,
                                    started_at=_now(), errors={}, result={})
                db.add(row)
                db.flush()
                run_id = row.id
            run = RUN_CLASSES[scenario](run_id, cfg)
            self.active[run_id] = run
        threading.Thread(target=self._control, args=(run,), daemon=True, name=f"sim{run_id}-ctl").start()
        threading.Thread(target=self._sample, args=(run,), daemon=True, name=f"sim{run_id}-mon").start()
        log_event(log, "simulation started", run_id=run_id, scenario=scenario, config=cfg)
        return run_id

    def stop(self, run_id: int) -> bool:
        run = self.active.get(run_id)
        if not run:
            return False
        run.stopped_by_user = True
        run.stop_event.set()
        cancelled = run.cancel_inflight()
        log_event(log, "simulation stop requested", run_id=run_id, cancelled_queries=cancelled)
        return True

    def live(self, run_id: int) -> dict[str, Any] | None:
        run = self.active.get(run_id)
        if not run:
            return None
        return {**run.stats.live(), "peak_db_connections": run.peak_db_connections,
                "probe_latency_ms": run.probe_latency_ms, "result": run.result,
                "remaining_s": max(0, round(run.deadline - time.monotonic(), 1))}

    def _control(self, run: BaseRun) -> None:
        pm.SIM_RUNNING.labels(run.scenario).set(1)
        try:
            run.run()
            while not run.should_stop() and any(t.is_alive() for t in run.threads):
                time.sleep(0.25)
            run.stop_event.set()
            run.cancel_inflight()
            for t in run.threads:
                t.join(timeout=20)
            run.status = "stopped" if run.stopped_by_user else "completed"
        except Exception as exc:  # noqa: BLE001
            run.stop_event.set()
            run.cancel_inflight()
            run.status = "failed"
            run.error_message = f"{type(exc).__name__}: {str(exc).splitlines()[0][:400]}"
            log.exception("simulation failed")
        finally:
            try:
                run.cleanup()
            finally:
                self._finalize(run)
                pm.SIM_RUNNING.labels(run.scenario).set(0)
                with self._lock:
                    self.active.pop(run.run_id, None)

    def _sample(self, run: BaseRun) -> None:
        while run.run_id in self.active and run.status == "running":
            live = run.stats.live()
            dbc = waiting = None
            try:
                c = collector.connection_stats()
                dbc, waiting = c["total"], c["waiting"]
                run.peak_db_connections = max(run.peak_db_connections, dbc)
            except Exception:  # noqa: BLE001
                pass
            try:
                with session_scope() as db:
                    db.add(SimulationMetric(
                        run_id=run.run_id, ts=_now(), elapsed_s=live["elapsed_s"],
                        active_workers=live["active_workers"], ops_total=live["ops_total"],
                        errors_total=live["failed"], ops_per_sec=live["ops_per_sec"],
                        avg_latency_ms=live["avg_latency_ms"], p95_latency_ms=live["p95_latency_ms"],
                        db_connections=dbc, db_waiting=waiting, probe_latency_ms=run.probe_latency_ms))
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.0)

    def _finalize(self, run: BaseRun) -> None:
        final = run.stats.final()
        run.result["last_errors"] = list(run.stats.last_errors)
        try:
            with session_scope() as db:
                row = db.get(SimulationRun, run.run_id)
                row.status = run.status
                row.finished_at = _now()
                row.peak_db_connections = run.peak_db_connections or None
                row.result = run.result
                row.error_message = run.error_message
                for k, v in final.items():
                    setattr(row, k, v)
        except Exception:  # noqa: BLE001
            log.exception("could not persist simulation result")
        log_event(log, "simulation finished", run_id=run.run_id, status=run.status, **final)

    def mark_orphans(self) -> int:
        """Runs left 'running' by a previous API process can never finish: mark them failed."""
        from sqlalchemy import update
        with session_scope() as db:
            res = db.execute(update(SimulationRun).where(SimulationRun.status == "running").values(
                status="failed", finished_at=_now(), error_message="Interrupted: API process restarted"))
            return res.rowcount or 0


manager = SimulationManager()
