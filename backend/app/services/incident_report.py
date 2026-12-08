"""Automatic incident summary reports ("resume report").

The monitoring agent opens a report as soon as it sees degradation (any WARNING/CRITICAL finding),
follows it up on every cycle while the incident lasts, and closes it as *recovered* after
RECOVERY_CYCLES consecutive healthy cycles. On closing it e-mails the summary.

Every number in a report is computed from data DBGuard stored during the incident window:
alerts, metric_snapshots, slow_query_logs, simulation_runs, performance_tests and
intervention_logs. Root causes and recommendations come from explicit rules over that evidence.
Report text is in Indonesian; section labels follow the dashboard (English).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agent.notifier import email_configured, send_text_email
from app.core.config import get_settings
from app.core.logging import log_event
from app.database.session import session_scope
from app.models import (Alert, IncidentReport, InterventionLog, MetricSnapshot, PerformanceTest,
                        SimulationRun, SlowQueryLog)
from app.services.settings_service import get_thresholds

log = logging.getLogger("dbguard.report")
settings = get_settings()

RECOVERY_CYCLES = 3            # consecutive healthy agent cycles before an incident counts as recovered
BASELINE_WINDOW = timedelta(minutes=10)
SCENARIO_NAME = {"concurrent_spike": "lonjakan concurrent user", "heavy_query": "heavy query",
                 "connection_pressure": "tekanan koneksi"}
_HEAVY_PATTERN = re.compile(r"date_trunc|GROUP BY p\.category|sum\(i\.quantity|GROUP BY u\.id", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings.report_timezone)
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _t(dt: datetime | None, with_date: bool = False) -> str:
    if dt is None:
        return "-"
    local = dt.astimezone(_tz())
    return local.strftime("%d %b %Y %H:%M:%S %Z" if with_date else "%H:%M:%S")


def _dur(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    s = int(round(seconds))
    if s < 60:
        return f"{s} detik"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} menit {s} detik" if s else f"{m} menit"
    h, m = divmod(m, 60)
    return f"{h} jam {m} menit"


def _num(v: float | None, d: int = 1) -> str:
    if v is None:
        return "-"
    return f"{v:,.{d}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _ms(v: float | None) -> str:
    if v is None:
        return "-"
    return f"{_num(v / 1000, 2)} s" if v >= 1000 else f"{_num(v, 1)} ms"


# ============================================================ evidence collection
def _collect(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    thr = get_thresholds()
    alerts = db.execute(select(Alert).where(Alert.created_at >= start, Alert.created_at <= end)
                        .order_by(Alert.created_at)).scalars().all()
    snaps = db.execute(select(MetricSnapshot).where(MetricSnapshot.ts >= start, MetricSnapshot.ts <= end)
                       .order_by(MetricSnapshot.ts)).scalars().all()
    base = db.execute(select(MetricSnapshot).where(MetricSnapshot.ts >= start - BASELINE_WINDOW,
                                                   MetricSnapshot.ts < start, MetricSnapshot.db_up.is_(True))
                      ).scalars().all()
    slow = db.execute(select(SlowQueryLog).where(SlowQueryLog.detected_at >= start - timedelta(seconds=5),
                                                 SlowQueryLog.detected_at <= end)).scalars().all()
    sims = db.execute(select(SimulationRun).where(
        SimulationRun.started_at <= end,
        or_(SimulationRun.finished_at.is_(None), SimulationRun.finished_at >= start))
        .order_by(SimulationRun.started_at)).scalars().all()
    tests = db.execute(select(PerformanceTest).where(
        PerformanceTest.started_at <= end,
        or_(PerformanceTest.finished_at.is_(None), PerformanceTest.finished_at >= start))).scalars().all()
    interventions = db.execute(select(InterventionLog).where(
        InterventionLog.created_at >= start, InterventionLog.created_at <= end)).scalars().all()
    resolved_in_window = db.execute(select(func.count()).select_from(Alert).where(
        Alert.resolved_at >= start, Alert.resolved_at <= end)).scalar_one()
    return {"thr": thr, "alerts": alerts, "snaps": snaps, "base": base, "slow": slow, "sims": sims,
            "tests": tests, "interventions": interventions, "resolved": resolved_in_window}


def _max(rows, attr):
    vals = [getattr(r, attr) for r in rows if getattr(r, attr) is not None]
    return max(vals) if vals else None


def _min(rows, attr):
    vals = [getattr(r, attr) for r in rows if getattr(r, attr) is not None]
    return min(vals) if vals else None


def _avg(rows, attr):
    vals = [getattr(r, attr) for r in rows if getattr(r, attr) is not None]
    return sum(vals) / len(vals) if vals else None


def _util(r: MetricSnapshot) -> float | None:
    if r.total_connections is None or not r.max_connections:
        return None
    return 100.0 * r.total_connections / r.max_connections


# ============================================================ report building
def build(start: datetime, end: datetime | None, status: str, *, trigger: str = "auto",
          follow_ups: int = 0) -> dict[str, Any]:
    """Build the full report content for [start, end or now]."""
    until = end or _now()
    with session_scope() as db:
        ev = _collect(db, start, until)
        return _compose(ev, start, end, until, status, trigger, follow_ups)


def _compose(ev: dict[str, Any], start: datetime, end: datetime | None, until: datetime, status: str,
             trigger: str, follow_ups: int) -> dict[str, Any]:
    thr, alerts, snaps, base = ev["thr"], ev["alerts"], ev["snaps"], ev["base"]
    sev = {"CRITICAL": 0, "WARNING": 0, "INFO": 0}
    for a in alerts:
        sev[a.severity] = sev.get(a.severity, 0) + 1

    # ---- metrics in the window (and baseline before it)
    utils = [(r.ts, _util(r)) for r in snaps if _util(r) is not None]
    peak_util_ts, peak_util = max(utils, key=lambda x: x[1]) if utils else (None, None)
    peak_conn = _max(snaps, "total_connections")
    max_conn = _max(snaps, "max_connections")
    down_samples = [r for r in snaps if not r.db_up]
    interval = settings.sampler_interval
    deadlocks = None
    dl = [r.deadlocks_total for r in snaps if r.deadlocks_total is not None]
    if len(dl) >= 2:
        deadlocks = max(0, max(dl) - min(dl))
    m = {
        "peak_connection_utilization_pct": round(peak_util, 1) if peak_util is not None else None,
        "peak_connection_utilization_at": peak_util_ts,
        "peak_connections": peak_conn, "max_connections": max_conn,
        "peak_waiting_sessions": _max(snaps, "waiting_sessions"),
        "peak_lock_waits": _max(snaps, "lock_waits"),
        "peak_active_slow_queries": _max(snaps, "slow_queries"),
        "longest_query_s": _max(snaps, "longest_query_s"),
        "deadlocks": deadlocks,
        "min_cache_hit_pct": _min(snaps, "cache_hit_ratio"),
        "peak_rollback_pct": _max(snaps, "error_rate_pct"),
        "avg_query_ms_before": _avg(base, "avg_query_ms"),
        "avg_query_ms_during": _avg(snaps, "avg_query_ms"),
        "peak_avg_query_ms": _max(snaps, "avg_query_ms"),
        "tps_before": _avg(base, "tps"), "tps_during": _avg(snaps, "tps"),
        "downtime_s": len(down_samples) * interval if down_samples else 0,
        "samples": len(snaps), "baseline_samples": len(base),
    }

    # ---- slow queries: grouped by masked pattern
    groups: dict[str, dict[str, Any]] = {}
    seen = set()
    for s in ev["slow"]:
        seen.add((s.pid, s.query_start))
        g = groups.setdefault(s.query_text, {"query": s.query_text, "query_id": s.query_id, "sessions": 0,
                                             "max_duration_s": 0.0, "applications": set(), "waits": set(),
                                             "severity": "WARNING"})
        g["sessions"] += 1
        g["max_duration_s"] = max(g["max_duration_s"], s.duration_s or 0)
        g["applications"].add(s.application_name or "unknown")
        if s.wait_event_type:
            g["waits"].add(f"{s.wait_event_type}/{s.wait_event}")
        if s.severity == "CRITICAL":
            g["severity"] = "CRITICAL"
    problem_queries = sorted(({**g, "applications": sorted(g["applications"]), "waits": sorted(g["waits"]),
                               "max_duration_s": round(g["max_duration_s"], 2)} for g in groups.values()),
                             key=lambda g: (-g["max_duration_s"], -g["sessions"]))[:6]

    # ---- connections: who held them (from connection alerts) + workloads running in the window
    apps: dict[str, int] = {}
    for a in alerts:
        for b in (a.details or {}).get("by_application", []):
            apps[b["application_name"]] = max(apps.get(b["application_name"], 0), b["connections"])
    problem_connections = [{"application_name": k, "peak_connections": v}
                           for k, v in sorted(apps.items(), key=lambda x: -x[1])[:6]]
    workloads = []
    for r in ev["sims"]:
        c = r.config or {}
        detail = {"concurrent_spike": f"{c.get('virtual_users')} virtual users, workload {c.get('workload_type')}"
                                      + (", + warehouse sync" if c.get("background_sync") else ""),
                  "heavy_query": f"{len(c.get('template_ids', []))} template, concurrency {c.get('concurrency')}",
                  "connection_pressure": f"{c.get('connections')} koneksi, mode {c.get('mode')}"}.get(r.scenario, "")
        workloads.append({"type": "simulation", "id": r.id, "scenario": r.scenario, "label": r.label,
                          "detail": detail, "status": r.status, "p95_latency_ms": r.p95_latency_ms,
                          "p99_latency_ms": r.p99_latency_ms, "failed_ops": r.failed_ops,
                          "errors": r.errors or {},
                          "warehouse_sync": {"runs": (r.result or {}).get("warehouse_sync_runs"),
                                             "last_ms": (r.result or {}).get("warehouse_sync_last_ms")}
                          if (r.result or {}).get("warehouse_sync_runs") else None})
    for t in ev["tests"]:
        workloads.append({"type": "k6", "id": t.id, "scenario": t.profile, "label": t.label,
                          "detail": f"k6 {t.profile}, {t.max_vus} VU", "status": t.status,
                          "p95_latency_ms": t.p95_latency_ms, "p99_latency_ms": t.p99_latency_ms,
                          "failed_ops": t.failed_requests, "errors": {}})

    # ---- root causes (rules over evidence)
    causes: list[dict[str, str]] = []
    spikes = [w for w in workloads if w["scenario"] == "concurrent_spike" or w["type"] == "k6"]
    if spikes:
        causes.append({"title": "Lonjakan concurrent user / request",
                       "evidence": "; ".join(f"{'Simulasi' if w['type'] == 'simulation' else 'Uji'} #{w['id']} "
                                             f"{w['label'] or w['scenario']} ({w['detail']})" for w in spikes[:3])})
    heavy_q = [q for q in problem_queries if _HEAVY_PATTERN.search(q["query"])]
    heavy_w = [w for w in workloads if w["scenario"] == "heavy_query" or "warehouse" in w["detail"]]
    if heavy_q or heavy_w:
        ev_txt = []
        if heavy_q:
            ev_txt.append(f"query agregasi berjalan hingga {_num(heavy_q[0]['max_duration_s'], 1)} s "
                          f"({heavy_q[0]['sessions']} sesi)")
        for w in heavy_w[:2]:
            sync = w.get("warehouse_sync")
            ev_txt.append(f"workload #{w['id']} {w['label'] or w['scenario']}"
                          + (f": warehouse sync dijalankan {sync['runs']}x, eksekusi terakhir {_ms(sync['last_ms'])}"
                             if sync and sync.get("runs") else ""))
        causes.append({"title": "Query sinkronisasi warehouse / analitik berat berjalan bersamaan",
                       "evidence": "; ".join(ev_txt)})
    if m["peak_connection_utilization_pct"] is not None and \
            m["peak_connection_utilization_pct"] >= thr["connection_warning_pct"]:
        causes.append({"title": "Peningkatan penggunaan koneksi",
                       "evidence": f"puncak {_num(m['peak_connection_utilization_pct'])}% "
                                   f"({m['peak_connections']}/{m['max_connections']} koneksi) pukul "
                                   f"{_t(m['peak_connection_utilization_at'])}"})
    if (m["peak_lock_waits"] or 0) > 0 or (m["deadlocks"] or 0) > 0:
        causes.append({"title": "Lock contention pada baris yang sama",
                       "evidence": f"hingga {m['peak_lock_waits'] or 0} sesi menunggu lock; "
                                   f"{m['deadlocks'] or 0} deadlock terdeteksi"})
    other_slow = [q for q in problem_queries if q not in heavy_q]
    if other_slow:
        q = other_slow[0]
        lock_bound = bool(q["waits"]) and all(w.startswith("Lock/") for w in q["waits"])
        causes.append({"title": "Query tertahan lock" if lock_bound else "Query berdurasi tinggi",
                       "evidence": f"`{q['query'][:140]}` hingga {_num(q['max_duration_s'], 1)} s "
                                   f"({q['sessions']} sesi"
                                   + (f", menunggu {', '.join(q['waits'])}" if q["waits"] else "") + ")"})
    if m["min_cache_hit_pct"] is not None and m["min_cache_hit_pct"] < thr["cache_hit_warning_pct"]:
        causes.append({"title": "Cache hit ratio turun",
                       "evidence": f"minimum {_num(m['min_cache_hit_pct'], 2)}%"})
    if m["downtime_s"]:
        causes.append({"title": "Database tidak dapat dihubungi",
                       "evidence": f"±{_dur(m['downtime_s'])} tanpa respons (sampel monitoring gagal)"})
    if not causes:
        causes.append({"title": "Tidak ada penyebab dominan yang terdeteksi",
                       "evidence": "alert terpicu tanpa pola beban yang jelas; periksa daftar alert"})

    # ---- impact
    impact: list[str] = []
    if m["avg_query_ms_before"] is not None and m["peak_avg_query_ms"] is not None:
        impact.append(f"Rata-rata durasi statement naik dari {_ms(m['avg_query_ms_before'])} (10 menit sebelumnya) "
                      f"hingga puncak {_ms(m['peak_avg_query_ms'])}.")
    elif m["peak_avg_query_ms"] is not None:
        impact.append(f"Puncak rata-rata durasi statement {_ms(m['peak_avg_query_ms'])}.")
    if m["peak_connections"] is not None:
        impact.append(f"Puncak {m['peak_connections']} dari {m['max_connections']} koneksi terpakai "
                      f"({_num(m['peak_connection_utilization_pct'])}%).")
    if m["longest_query_s"]:
        impact.append(f"Query terlama berjalan {_num(m['longest_query_s'], 1)} s "
                      f"(threshold critical {_num(thr['slow_query_critical_s'])} s).")
    for w in workloads:
        if w["p95_latency_ms"] is not None:
            impact.append(f"Latency {'simulasi' if w['type'] == 'simulation' else 'k6'} #{w['id']} "
                          f"({w['label'] or w['scenario']}): p95 {_ms(w['p95_latency_ms'])}, "
                          f"p99 {_ms(w['p99_latency_ms'])}, {w['failed_ops'] or 0} operasi gagal"
                          + (f" ({', '.join(f'{k} {v}' for k, v in list(w['errors'].items())[:3])})"
                             if w["errors"] else "") + ".")
    if m["peak_waiting_sessions"]:
        impact.append(f"Hingga {m['peak_waiting_sessions']} sesi menunggu lock secara bersamaan.")
    if m["deadlocks"]:
        impact.append(f"{m['deadlocks']} transaksi dibatalkan PostgreSQL karena deadlock.")
    if m["tps_before"] is not None and m["tps_during"] is not None:
        impact.append(f"Throughput rata-rata {_num(m['tps_during'])} tx/s selama insiden "
                      f"(sebelumnya {_num(m['tps_before'])} tx/s).")
    if m["peak_rollback_pct"]:
        impact.append(f"Rasio rollback tertinggi {_num(m['peak_rollback_pct'], 2)}%.")
    if m["downtime_s"]:
        impact.append(f"Database tidak tersedia ±{_dur(m['downtime_s'])}.")
    if not impact:
        impact.append("Tidak ada dampak terukur pada metrik yang tersimpan.")

    # ---- what the agent did
    emails_sent = sum(1 for a in alerts if a.email_status == "sent")
    emails_failed = sum(1 for a in alerts if a.email_status.startswith("failed"))
    actions = [f"Mendeteksi {len(alerts)} alert (CRITICAL {sev['CRITICAL']}, WARNING {sev['WARNING']}, "
               f"INFO {sev['INFO']}); kejadian berulang digabung per kunci (deduplikasi)."]
    if seen:
        actions.append(f"Mencatat {len(seen)} slow query (≥ {_num(thr['slow_query_warning_s'])} s) ke slow query log, "
                       f"dikelompokkan menjadi {len(groups)} pola query.")
    if email_configured() or emails_sent or emails_failed:
        actions.append(f"Mengirim {emails_sent} email alert ke {settings.alert_email or '-'}"
                       + (f"; {emails_failed} gagal terkirim" if emails_failed else "") + ".")
    else:
        actions.append("Email alert tidak dikirim karena SMTP belum dikonfigurasi.")
    actions.append("Memberikan rekomendasi tindakan pada setiap alert.")
    if ev["interventions"]:
        executed = sum(1 for i in ev["interventions"] if i.executed)
        actions.append(f"Memproses {len(ev['interventions'])} permintaan intervensi query "
                       f"({executed} dieksekusi, sisanya dry-run/ditolak oleh pemeriksaan keamanan).")
    if ev["resolved"]:
        actions.append(f"Menutup otomatis {ev['resolved']} alert setelah kondisinya kembali normal.")
    actions.append(f"Memantau database setiap {_num(thr['monitoring_interval_s'], 0)} s dan memperbarui laporan ini "
                   f"{follow_ups} kali" + (f" hingga pulih pukul {_t(end)}." if status == "recovered" else
                                           " (masih berlangsung)." if status == "ongoing" else "."))

    # ---- recovery
    duration = (until - start).total_seconds()
    if status == "recovered":
        recovery = {"state": "Recovered", "text": f"Pulih pukul {_t(end)} setelah {_dur(duration)}; "
                                                    f"{RECOVERY_CYCLES} cycle monitoring berturut-turut sehat."}
    elif status == "ongoing":
        recovery = {"state": "Ongoing", "text": f"Degradasi masih berlangsung ({_dur(duration)} sejak "
                                                 f"{_t(start)}). Agent terus memantau."}
    else:
        open_now = sum(1 for a in alerts if a.resolved_at is None and a.severity != "INFO")
        recovery = {"state": "Recovered" if open_now == 0 else "Degraded",
                    "text": "Semua alert pada periode ini sudah selesai." if open_now == 0
                    else f"{open_now} alert WARNING/CRITICAL masih terbuka."}

    # ---- prevention recommendations
    recs: list[str] = []
    qtext = " ".join(q["query"] for q in problem_queries)
    if "reference_code" in qtext or any(w["type"] == "k6" for w in workloads):
        recs.append("Optimasi query dengan index yang sesuai, misalnya index pada transactions(reference_code) "
                    "untuk lookup pembayaran. Verifikasi dengan eksperimen before/after di Query Analyzer.")
    if heavy_q or heavy_w:
        recs.append("Jadwalkan sinkronisasi warehouse di luar jam sibuk (bukan saat periode FRS), atau jalankan "
                    "di read replica / materialized view yang di-refresh berkala.")
    if any(c["title"].startswith(("Peningkatan penggunaan koneksi", "Lonjakan")) for c in causes):
        recs.append("Evaluasi connection pool: batasi ukuran pool per aplikasi dan gunakan pooler "
                    "(PgBouncer, transaction mode) agar lonjakan user tidak menghabiskan max_connections.")
    if (m["peak_lock_waits"] or 0) > 0 or m["deadlocks"]:
        recs.append("Perpendek transaksi yang mengubah baris populer (stok produk) dan kunci baris dengan urutan "
                    "konsisten (misalnya ORDER BY product_id) untuk mencegah lock contention dan deadlock.")
    if any(a.metric_name == "idle_in_transaction" for a in alerts):
        recs.append("Set idle_in_transaction_session_timeout agar transaksi yang menggantung tidak menahan lock.")
    if m["min_cache_hit_pct"] is not None and m["min_cache_hit_pct"] < thr["cache_hit_warning_pct"]:
        recs.append("Kurangi full scan pada tabel besar dan evaluasi shared_buffers agar working set tetap di memori.")
    if m["downtime_s"]:
        recs.append("Siapkan health check dan restart otomatis, serta pantau kapasitas server database.")
    recs.append("Lakukan uji beban (k6 profil spike) sebelum periode FRS dengan jumlah user yang diproyeksikan, "
                "dan tetapkan statement_timeout untuk query non-interaktif.")

    # ---- timeline
    timeline = []
    for a in alerts:
        timeline.append({"at": a.created_at, "event": f"[{a.severity}] {a.title}"})
        if a.resolved_at and a.resolved_at <= until:
            timeline.append({"at": a.resolved_at, "event": f"Resolved: {a.title}"})
    for w in ev["sims"]:
        timeline.append({"at": w.started_at, "event": f"Simulasi #{w.id} dimulai ({SCENARIO_NAME.get(w.scenario, w.scenario)})"})
    timeline.sort(key=lambda x: x["at"])
    if len(timeline) > 40:
        timeline = timeline[:20] + [{"at": timeline[20]["at"], "event": f"… {len(timeline) - 40} kejadian lain …"}] + timeline[-20:]

    label = next((w["label"] for w in workloads if w["label"]), None)
    local_start = start.astimezone(_tz())
    title = (f"Degradasi database {local_start.strftime('%d %b %Y %H:%M')}"
             + (f" – {label}" if label else ""))
    summary = {
        "critical_incidents": sev["CRITICAL"], "warning_incidents": sev["WARNING"], "info_incidents": sev["INFO"],
        "total_alerts": len(alerts),
        "peak_connection_utilization_pct": m["peak_connection_utilization_pct"],
        "slow_queries_detected": len(seen), "slow_query_patterns": len(groups),
        "database_status": recovery["state"], "duration_s": round(duration, 1),
        "deadlocks": m["deadlocks"], "longest_query_s": m["longest_query_s"],
    }
    content = {
        "window": {"start": start, "end": end, "until": until, "timezone": settings.report_timezone},
        "metrics": m, "root_causes": causes, "impact": impact, "problem_queries": problem_queries,
        "problem_connections": problem_connections, "workloads": workloads, "automated_response": actions,
        "recovery": recovery, "recommendations": recs, "timeline": timeline,
        "alerts": [{"id": a.id, "severity": a.severity, "title": a.title, "created_at": a.created_at,
                    "resolved_at": a.resolved_at, "email_status": a.email_status} for a in alerts[:50]],
        "note": "Semua angka dihitung dari data DBGuard (alerts, metric_snapshots, slow_query_logs, "
                "simulation_runs, performance_tests, intervention_logs) pada periode laporan.",
    }
    return {"title": title, "summary": summary, "content": content,
            "markdown": to_markdown(title, summary, content, status, trigger)}


def to_markdown(title: str, s: dict[str, Any], c: dict[str, Any], status: str, trigger: str) -> str:
    w = c["window"]
    L = [f"# DBGuard — Incident Summary", "", f"**{title}**", "",
         f"- Periode: {_t(w['start'], True)} → {_t(w['end'], True) if w['end'] else 'sekarang (masih berlangsung)'}",
         f"- Durasi: {_dur(s['duration_s'])}",
         f"- Dibuat: {'otomatis oleh monitoring agent' if trigger == 'auto' else 'manual'}", "",
         "| Critical incidents | Peak connection utilization | Slow queries detected | Database status |",
         "|---|---|---|---|",
         f"| {s['critical_incidents']} | {_num(s['peak_connection_utilization_pct'])}% | "
         f"{s['slow_queries_detected']} | {s['database_status']} |", "",
         f"Alert per severity: CRITICAL {s['critical_incidents']} · WARNING {s['warning_incidents']} · "
         f"INFO {s['info_incidents']}", "",
         "## Root cause", ""]
    L += [f"- **{x['title']}**: {x['evidence']}" for x in c["root_causes"]]
    L += ["", "## Impact", ""] + [f"- {x}" for x in c["impact"]]
    if c["problem_queries"]:
        L += ["", "## Problematic queries", "", "| Query (literal disamarkan) | Sesi | Durasi maks | Aplikasi |",
              "|---|---|---|---|"]
        L += [f"| `{q['query'][:110].replace('|', '/')}` | {q['sessions']} | {_num(q['max_duration_s'], 1)} s | "
              f"{', '.join(q['applications'])[:60]} |" for q in c["problem_queries"]]
    if c["problem_connections"] or c["workloads"]:
        L += ["", "## Problematic connections & workloads", ""]
        L += [f"- `{p['application_name']}`: hingga {p['peak_connections']} koneksi" for p in c["problem_connections"]]
        L += [f"- {'Simulasi' if x['type'] == 'simulation' else 'k6'} #{x['id']} {x['label'] or x['scenario']}: "
              f"{x['detail']} ({x['status']})" for x in c["workloads"]]
    L += ["", "## Automated response", ""] + [f"- {x}" for x in c["automated_response"]]
    L += ["", "## Recovery status", "", f"**{c['recovery']['state']}**: {c['recovery']['text']}"]
    L += ["", "## Recommendation", ""] + [f"- {x}" for x in c["recommendations"]]
    if c["timeline"]:
        L += ["", "## Timeline", ""] + [f"- {_t(e['at'])} {e['event']}" for e in c["timeline"]]
    L += ["", f"_{c['note']}_", ""]
    return "\n".join(L)


# ============================================================ persistence / follow-up
def _apply(row: IncidentReport, built: dict[str, Any]) -> None:
    row.title, row.summary, row.content, row.markdown = (built["title"], _jsonable(built["summary"]),
                                                        _jsonable(built["content"]), built["markdown"])
    row.updated_at = _now()


def _jsonable(o):
    from fastapi.encoders import jsonable_encoder
    return jsonable_encoder(o)


def create_window_report(start: datetime, end: datetime) -> int:
    built = build(start, end, "window", trigger="manual")
    with session_scope() as db:
        row = IncidentReport(status="window", trigger="manual", started_at=start, ended_at=end, title="")
        _apply(row, built)
        db.add(row)
        db.flush()
        return row.id


def email_report(report_id: int) -> str:
    with session_scope() as db:
        row = db.get(IncidentReport, report_id)
        if row is None:
            raise ValueError("Report not found")
        status = send_text_email(f"[DBGuard] Incident summary: {row.title}", row.markdown)
        row.email_status = status
        if status == "sent":
            row.email_sent_at = _now()
        return status


class IncidentTracker:
    """Called by the agent after each cycle: opens, follows up and closes incident reports."""

    def update(self, degraded: bool, first_alert_at: datetime | None = None) -> dict[str, Any] | None:
        now = _now()
        with session_scope() as db:
            row = db.execute(select(IncidentReport).where(IncidentReport.status == "ongoing", IncidentReport.trigger == "auto")
                             .order_by(IncidentReport.id.desc()).limit(1)).scalar_one_or_none()
            if row is None and not degraded:
                return None
            if row is None:
                earliest = db.execute(select(func.min(Alert.created_at)).where(
                    Alert.resolved_at.is_(None), Alert.severity != "INFO",
                    Alert.created_at >= now - timedelta(minutes=30))).scalar_one_or_none()
                # slow queries are logged during collection, a moment before alerts are stored
                first_slow = db.execute(select(func.min(SlowQueryLog.detected_at)).where(
                    SlowQueryLog.detected_at >= now - timedelta(seconds=2 * get_thresholds()["monitoring_interval_s"] + 5))
                ).scalar_one_or_none()
                start = min(first_alert_at or now, earliest or now, first_slow or now, now)
                row = IncidentReport(status="ongoing", trigger="auto", started_at=start, last_degraded_at=now,
                                     healthy_checks=0, follow_ups=0, title="")
                db.add(row)
                db.flush()
                log_event(log, "incident opened", report_id=row.id)
            if degraded:
                row.last_degraded_at = now
                row.healthy_checks = 0
            else:
                row.healthy_checks += 1
            row.follow_ups += 1
            recovered = row.healthy_checks >= RECOVERY_CYCLES
            if recovered:
                row.status = "recovered"
                row.ended_at = row.last_degraded_at or now
            report_id, start, end, status, fu = row.id, row.started_at, row.ended_at, row.status, row.follow_ups
        built = build(start, end, status, follow_ups=fu)
        with session_scope() as db:
            row = db.get(IncidentReport, report_id)
            _apply(row, built)
        if recovered:
            log_event(log, "incident recovered", report_id=report_id, **{k: v for k, v in built["summary"].items()
                                                                        if not isinstance(v, (dict, list))})
            if email_configured():
                email_report(report_id)
        return {"report_id": report_id, "status": status}


tracker = IncidentTracker()
