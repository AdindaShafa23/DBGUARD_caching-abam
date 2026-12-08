"""Integration tests: API ↔ PostgreSQL (real database, real statistics)."""
import time

from sqlalchemy import text

from app.database.session import engine


def wait_for(client, path, pred, timeout=60):
    deadline = time.time() + timeout
    body = None
    while time.time() < deadline:
        body = client.get(path).json()
        if pred(body):
            return body
        time.sleep(1)
    raise AssertionError(f"timeout waiting on {path}: {body}")


# ------------------------------------------------------------------ health & database
def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["database"]["up"] is True and body["database"]["latency_ms"] is not None


def test_database_connectivity_and_seed():
    with engine.connect() as c:
        assert c.execute(text("SELECT 1")).scalar() == 1
        assert c.execute(text("SELECT count(*) FROM transactions")).scalar() > 1000
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == head


def test_statistics_access():
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_stat_activity")).scalar() >= 1
        assert c.execute(text("SELECT xact_commit FROM pg_stat_database WHERE datname = current_database()")).scalar() > 0


# ------------------------------------------------------------------ dashboard / monitoring
def test_overview_reports_real_kpis(client):
    wait_for(client, "/api/dashboard/overview", lambda b: b["last_updated"] is not None, 15)
    b = client.get("/api/dashboard/overview").json()
    assert b["health"]["status"] in ("HEALTHY", "WARNING", "CRITICAL")
    names = {k["name"] for k in b["kpis"]}
    assert {"Database Status", "Active Connections", "Maximum Connections", "Connection Utilization", "Slow Queries",
            "Transactions / sec", "Cache Hit Ratio", "Avg Query Duration"} <= names
    max_conn = next(k for k in b["kpis"] if k["name"] == "Maximum Connections")["value"]
    with engine.connect() as c:
        assert max_conn == int(c.execute(text("SHOW max_connections")).scalar())


def test_history(client):
    b = client.get("/api/dashboard/history?minutes=15").json()
    assert "points" in b and b["bucket_s"] >= 1
    assert client.get("/api/dashboard/history?minutes=0").status_code == 422


def test_monitoring_endpoints(client):
    c = client.get("/api/monitoring/connections").json()
    assert c["total"] >= 1 and c["max_connections"] > 0 and 0 <= c["utilization_pct"] <= 100
    q = client.get("/api/monitoring/queries").json()
    assert "running" in q and "top_statements" in q
    assert "lock_waits" in client.get("/api/monitoring/locks").json()
    d = client.get("/api/monitoring/database").json()
    assert d["info"]["database_name"] and d["info"]["size_bytes"] > 0 and d["metric_sources"]


# ------------------------------------------------------------------ simulations
def test_simulation_validation(client):
    assert client.post("/api/simulations/start", json={"scenario": "nope"}).status_code == 422
    r = client.post("/api/simulations/start", json={"scenario": "concurrent_spike",
                                                    "config": {"virtual_users": 10000}})
    assert r.status_code == 422
    r = client.post("/api/simulations/start", json={"scenario": "concurrent_spike",
                                                    "config": {"virtual_users": 5, "ramp_up_s": 30, "duration_s": 10}})
    assert r.status_code == 422 and "ramp_up_s" in r.json()["detail"]
    r = client.post("/api/simulations/start", json={"scenario": "heavy_query",
                                                    "config": {"template_ids": ["not_a_template"]}})
    assert r.status_code == 422
    assert client.get("/api/simulations/999999").status_code == 404
    assert client.post("/api/simulations/999999/stop").status_code == 404


def test_concurrent_spike_runs_and_persists(client):
    r = client.post("/api/simulations/start", json={"scenario": "concurrent_spike", "label": "pytest",
                                                    "config": {"virtual_users": 5, "ramp_up_s": 1, "duration_s": 5,
                                                               "workload_type": "select", "think_time_ms": 0}})
    assert r.status_code == 201, r.text
    run_id = r.json()["id"]
    assert client.post("/api/simulations/start", json={"scenario": "concurrent_spike",
                                                       "config": {"duration_s": 5, "ramp_up_s": 0}}).status_code == 409
    b = wait_for(client, f"/api/simulations/{run_id}", lambda x: x["status"] != "running", 40)
    assert b["status"] == "completed" and b["success_ops"] > 0 and b["p95_latency_ms"] is not None
    res = client.get(f"/api/simulations/{run_id}/results").json()
    assert len(res["metrics"]) >= 2


def test_heavy_query_and_stop(client):
    r = client.post("/api/simulations/start", json={"scenario": "heavy_query", "config": {
        "template_ids": ["status_window_filter"], "concurrency": 1, "duration_s": 60, "capture_plans": True}})
    assert r.status_code == 201
    run_id = r.json()["id"]
    time.sleep(3)
    assert client.post(f"/api/simulations/{run_id}/stop").status_code == 200
    b = wait_for(client, f"/api/simulations/{run_id}", lambda x: x["status"] != "running", 30)
    assert b["status"] == "stopped"
    assert b["result"]["plans"]["status_window_filter"]["execution_ms"] is not None


def test_connection_pressure_opens_bounded_connections(client):
    r = client.post("/api/simulations/start", json={"scenario": "connection_pressure", "config": {
        "connections": 5, "mode": "idle", "ramp_up_s": 0, "duration_s": 5}})
    assert r.status_code == 201
    run_id = r.json()["id"]
    b = wait_for(client, f"/api/simulations/{run_id}", lambda x: x["status"] != "running", 40)
    assert b["status"] == "completed" and b["result"]["opened"] == 5 and b["peak_db_connections"] >= 5


# ------------------------------------------------------------------ queries
def test_query_analyze(client):
    assert client.post("/api/queries/analyze", json={"template_id": "nope"}).status_code == 422
    assert client.post("/api/queries/analyze", json={"template_id": "top_customers",
                                                     "params": {"limit": -5}}).status_code == 422
    r = client.post("/api/queries/analyze", json={"template_id": "lookup_by_reference", "analyze": True})
    assert r.status_code == 200
    a = r.json()
    assert a["execution_ms"] is not None and a["summary"]["node_types"] and a["recommendations"]
    p = client.get(f"/api/queries/{a['id']}/plan").json()
    assert p["plan"]["Plan"]["Node Type"] and p["sql"].startswith("SELECT")
    assert any(h["id"] == a["id"] for h in client.get("/api/queries/history").json())


def test_optimization_experiment(client):
    r = client.post("/api/queries/optimizations/run", json={"case_id": "reference_lookup_index", "samples": 2})
    assert r.status_code == 200, r.text
    c = r.json()
    assert len(c["before_samples"]) == 2 and c["index_used_after"] is True
    assert c["after_ms"] < c["before_ms"]
    cases = client.get("/api/queries/optimizations").json()["cases"]
    assert next(x for x in cases if x["id"] == "reference_lookup_index")["index_present"] is True


# ------------------------------------------------------------------ agent, alerts, intervention
def test_agent_detects_slow_query_and_stores_alert(client):
    client.put("/api/settings/thresholds", json={"values": {"slow_query_warning_s": 1, "slow_query_critical_s": 30}})
    try:
        r = client.post("/api/simulations/start", json={"scenario": "connection_pressure", "config": {
            "connections": 2, "mode": "active", "sleep_s": 6, "ramp_up_s": 0, "duration_s": 8}})
        assert r.status_code == 201
        time.sleep(2.5)
        res = client.post("/api/agent/run-once").json()
        assert res["ok"] is True and res["findings"] >= 1
        alerts = client.get("/api/alerts?status=open").json()
        slow = [a for a in alerts if a["metric_name"] == "query_duration"]
        assert slow and slow[0]["recommended_action"] and slow[0]["threshold"] == 1
        aid = slow[0]["id"]
        ack = client.post(f"/api/alerts/{aid}/acknowledge", json={"acknowledged_by": "pytest"}).json()
        assert ack["acknowledged"] is True and ack["acknowledged_by"] == "pytest"
        logs = client.get("/api/queries/slow").json()["detected"]
        assert any("pg_sleep" in x["query_text"] for x in logs)
        # guarded intervention: simulation session is eligible, but execution stays dry-run by default
        pid = slow[0]["pid"]
        d = client.post("/api/interventions", json={"pid": pid, "action": "cancel", "dry_run": True}).json()
        assert d["eligible"] is True and d["executed"] is False
        run_id = r.json()["id"]
        wait_for(client, f"/api/simulations/{run_id}", lambda x: x["status"] != "running", 30)
    finally:
        client.put("/api/settings/thresholds", json={"values": {"slow_query_warning_s": 2, "slow_query_critical_s": 5}})


def test_intervention_refuses_non_simulation_session(client):
    with engine.connect() as c:
        own = c.execute(text("SELECT pg_backend_pid()")).scalar()
        d = client.post("/api/interventions", json={"pid": own, "action": "terminate", "dry_run": False,
                                                    "confirm": f"terminate {own}"}).json()
        assert d["eligible"] is False and d["executed"] is False
        assert c.execute(text("SELECT 1")).scalar() == 1   # our session survived


def test_alert_endpoints(client):
    assert client.get("/api/alerts/999999").status_code == 404
    assert client.post("/api/alerts/999999/acknowledge").status_code == 404
    assert client.get("/api/alerts?severity=BOGUS").status_code == 422
    assert "open_unacknowledged" in client.get("/api/alerts/summary").json()


def test_agent_start_stop(client):
    assert client.post("/api/agent/stop").json()["enabled"] is False
    assert client.post("/api/agent/start").json()["enabled"] is True
    assert "process_alive" in client.get("/api/agent/status").json()


# ------------------------------------------------------------------ settings & workload
def test_settings_validation(client):
    s = client.get("/api/settings").json()
    assert "thresholds" in s and "password" not in str(s["environment"]).lower()
    assert client.put("/api/settings/thresholds", json={"values": {"connection_warning_pct": 500}}).status_code == 422
    assert client.put("/api/settings/thresholds", json={"values": {"unknown_key": 1}}).status_code == 422
    r = client.put("/api/settings/thresholds", json={"values": {"connection_warning_pct": 95}})
    assert r.status_code == 422  # must stay below critical (90)


def test_workload_endpoints(client):
    assert client.get("/api/workload/users/1/orders").status_code == 200
    assert client.get("/api/workload/transactions/lookup?reference=TRX-C4CA4238A0B9").json()["found"] is True
    assert client.get("/api/workload/catalog?category=Books").status_code == 200
    assert client.get("/api/workload/catalog?category=Nope").status_code == 422
    assert client.post("/api/workload/checkout", json={"user_id": 1, "items": 2}).status_code == 201
    assert client.get("/api/workload/transactions/lookup?reference=bad'ref").status_code == 422


def test_performance_validation(client):
    assert client.post("/api/performance-tests/start", json={"profile": "baseline", "vus": 100000}).status_code == 422
    assert client.post("/api/performance-tests/start", json={"profile": "nope"}).status_code == 422
    assert client.get("/api/performance-tests/compare?ids=1").status_code == 422
    assert client.get("/api/performance-tests/999999").status_code == 404


# ------------------------------------------------------------------ incident summary reports
def test_incident_tracker_lifecycle(client):
    """Agent follow-up: degraded cycle opens a report, it is refreshed, and closed after N healthy cycles."""
    from app.services.incident_report import RECOVERY_CYCLES, tracker
    client.post("/api/agent/stop")              # keep the background agent from touching the report
    try:
        first = tracker.update(True)
        assert first["status"] == "ongoing"
        rid = first["report_id"]
        # the background agent may already have opened this incident: count follow-ups from here
        base = client.get(f"/api/reports/{rid}").json()["follow_ups"]
        assert tracker.update(True)["report_id"] == rid          # follow-up of the same incident
        statuses = [tracker.update(False)["status"] for _ in range(RECOVERY_CYCLES)]
        assert statuses[-1] == "recovered" and all(s == "ongoing" for s in statuses[:-1])
        assert tracker.update(False) is None                      # nothing open, healthy → no new report
        r = client.get(f"/api/reports/{rid}").json()
        assert r["status"] == "recovered" and r["ended_at"] and r["follow_ups"] == base + 1 + RECOVERY_CYCLES
        c = r["content"]
        for key in ("root_causes", "impact", "problem_queries", "automated_response", "recovery",
                    "recommendations", "timeline"):
            assert key in c
        assert c["recovery"]["state"] == "Recovered"
        assert {"critical_incidents", "peak_connection_utilization_pct", "slow_queries_detected",
                "database_status"} <= set(r["summary"])
        md = client.get(f"/api/reports/{rid}/markdown")
        assert md.status_code == 200 and md.text.startswith("# DBGuard — Incident Summary")
        assert "## Root cause" in md.text and "## Recommendation" in md.text
    finally:
        client.post("/api/agent/start")


def test_report_generation_on_request(client):
    r = client.post("/api/reports/generate", json={"minutes": 15})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "window" and body["trigger"] == "manual" and body["markdown"]
    assert any(x["id"] == body["id"] for x in client.get("/api/reports").json())
    assert client.post("/api/reports/generate", json={}).status_code == 422
    assert client.post("/api/reports/generate", json={"minutes": 0}).status_code == 422
    assert client.get("/api/reports/999999").status_code == 404
    assert client.get("/api/reports/999999/markdown").status_code == 404
    assert client.post("/api/reports/999999/email").status_code == 404
