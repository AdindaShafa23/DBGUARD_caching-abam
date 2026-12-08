"""Pure unit tests (no database needed)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.monitoring.health import evaluate
from app.services.masking import mask_sql
from app.services.plan_parser import recommend, summarize
from app.services.query_templates import get_template
from app.simulation.stats import RunStats, classify_error, percentile

THR = {"connection_warning_pct": 70, "connection_critical_pct": 90, "slow_query_warning_s": 2,
       "slow_query_critical_s": 5, "cache_hit_warning_pct": 90}


def test_mask_sql_hides_literals_and_passwords():
    s = mask_sql("SELECT * FROM t WHERE email = 'a@b.c' AND id = 42 AND x = 3.5; ALTER ROLE r PASSWORD 'secret'")
    assert "a@b.c" not in s and "42" not in s and "secret" not in s
    assert "'?'" in s and "?" in s


def test_percentile():
    assert percentile([], 95) is None
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile(list(range(1, 101)), 95) == pytest.approx(95.05)


def test_run_stats_records_errors_by_class():
    s = RunStats()
    s.record(10, True)
    s.record(20, True)
    s.record(5, False, TimeoutError("QueuePool limit of size 5 overflow 0 reached"))
    f = s.final()
    assert f["total_ops"] == 3 and f["failed_ops"] == 1 and f["avg_latency_ms"] == 15
    assert f["errors"] == {"PoolTimeout": 1}
    assert classify_error(Exception("FATAL: sorry, too many clients already")) == "TooManyConnections"


def test_template_binding_validates_parameters():
    t = get_template("revenue_by_category_month")
    assert t.bind({}) == {"days": 180}
    with pytest.raises(ValueError):
        t.bind({"days": 9999})
    with pytest.raises(ValueError):
        t.bind({"evil": 1})
    with pytest.raises(ValueError):
        get_template("lookup_by_reference").bind({"reference": "x'; DROP TABLE users; --"})
    with pytest.raises(ValueError):
        get_template("does_not_exist")


def _now():
    return datetime.now(timezone.utc)


def test_health_unknown_when_no_or_stale_sample():
    assert evaluate(None, None, THR)["status"] == "UNKNOWN"
    assert evaluate({"db_up": True}, _now() - timedelta(minutes=5), THR)["status"] == "UNKNOWN"


def test_health_states():
    base = {"db_up": True, "max_connections": 100, "total_connections": 10, "longest_query_s": 0,
            "slow_queries": 0, "lock_waits": 0, "cache_hit_ratio": 99.0}
    assert evaluate(base, _now(), THR)["status"] == "HEALTHY"
    assert evaluate({**base, "total_connections": 75}, _now(), THR)["status"] == "WARNING"
    assert evaluate({**base, "total_connections": 95}, _now(), THR)["status"] == "CRITICAL"
    assert evaluate({**base, "longest_query_s": 6, "slow_queries": 1}, _now(), THR)["status"] == "CRITICAL"
    assert evaluate(base, _now(), THR, new_deadlocks=2)["status"] == "CRITICAL"
    assert evaluate({"db_up": False, "error": "refused"}, _now(), THR)["status"] == "CRITICAL"


def test_plan_parser_flags_seq_scan_with_selective_filter():
    plan = [{"Plan": {"Node Type": "Seq Scan", "Relation Name": "transactions", "Total Cost": 9000.0,
                      "Plan Rows": 1, "Actual Rows": 1, "Actual Loops": 1, "Actual Total Time": 25.0,
                      "Filter": "((reference_code)::text = 'X'::text)", "Rows Removed by Filter": 400000},
             "Planning Time": 0.1, "Execution Time": 25.0}]
    s = summarize(plan)
    assert s["uses_index"] is False and s["execution_ms"] == 25.0
    recs = recommend(s, "SELECT 1", 2000)
    assert recs[0]["severity"] == "high" and "reference_code" in recs[0]["detail"]


def test_report_reflects_measured_evidence():
    """Root causes, impact and recommendations are derived only from stored evidence."""
    from types import SimpleNamespace as NS

    from app.services.incident_report import _compose
    t0 = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)
    snap = lambda s, **kw: NS(**{"ts": t0 + timedelta(seconds=s), "db_up": True, "total_connections": 20,  # noqa: E731
                                 "max_connections": 100, "waiting_sessions": 0, "lock_waits": 0, "slow_queries": 0,
                                 "longest_query_s": 0, "deadlocks_total": 5, "cache_hit_ratio": 99.0,
                                 "error_rate_pct": 0.0, "avg_query_ms": 5.0, "tps": 50.0, **kw})
    alert = NS(id=1, severity="CRITICAL", title="x", created_at=t0, resolved_at=t0 + timedelta(seconds=40),
               email_status="sent", details={}, metric_name="query_duration")
    slow = NS(pid=1, query_start=t0, query_text="SELECT p.category, date_trunc('?', t.created_at) ...",
              query_id="9", duration_s=7.5, application_name="dbguard-sim-heavy_query-1",
              wait_event_type=None, wait_event=None, severity="CRITICAL")
    sim = NS(id=7, scenario="concurrent_spike", label="FRS", config={"virtual_users": 100, "workload_type": "mixed",
             "background_sync": True}, status="completed", p95_latency_ms=2500.0, p99_latency_ms=9000.0,
             failed_ops=3, errors={"DeadlockDetected": 3}, result={"warehouse_sync_runs": 4, "warehouse_sync_last_ms": 6100.0},
             started_at=t0)
    ev = {"thr": THR | {"lock_wait_warning_s": 5, "monitoring_interval_s": 10},
          "alerts": [alert], "snaps": [snap(0), snap(10, total_connections=85, lock_waits=4, deadlocks_total=8,
                                                        avg_query_ms=420.0)],
          "base": [snap(-60)], "slow": [slow], "sims": [sim], "tests": [], "interventions": [], "resolved": 1}
    out = _compose(ev, t0, t0 + timedelta(seconds=40), t0 + timedelta(seconds=40), "recovered", "auto", 5)
    s, c = out["summary"], out["content"]
    assert s["critical_incidents"] == 1 and s["peak_connection_utilization_pct"] == 85.0
    assert s["slow_queries_detected"] == 1 and s["database_status"] == "Recovered" and s["deadlocks"] == 3
    titles = [x["title"] for x in c["root_causes"]]
    assert any("Lonjakan" in t for t in titles) and any("warehouse" in t for t in titles)
    assert any("koneksi" in t for t in titles) and any("Lock contention" in t for t in titles)
    assert any("6,10 s" in x["evidence"] for x in c["root_causes"])          # measured sync duration
    assert any("5,0 ms" in i and "420,0 ms" in i for i in c["impact"])        # before vs peak
    assert any("luar jam sibuk" in r for r in c["recommendations"])
    assert any("connection pool" in r for r in c["recommendations"])
    assert "Recovered" in out["markdown"] and "## Automated response" in out["markdown"]
