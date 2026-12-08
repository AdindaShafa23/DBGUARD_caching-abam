"""Runs k6 performance tests as a bounded, cancellable subprocess and persists the summary."""
from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text, update

from app.core.config import get_settings
from app.core.logging import log_event
from app.database.session import engine, session_scope
from app.models import PerformanceTest
from app.simulation.stats import percentile

log = logging.getLogger("dbguard.k6")
settings = get_settings()

PROFILES = {
    "baseline": "Constant small number of VUs: normal application performance.",
    "load": "Progressive ramp 25% → 50% → 100% of VUs, hold, ramp down.",
    "spike": "Low traffic, sudden 5-second jump to max VUs, hold, drop, observe recovery.",
}


def _script_path() -> Path:
    for p in (Path(os.environ.get("K6_SCRIPT", "")),
              Path(__file__).resolve().parents[3] / "testing" / "k6" / "dbguard.js",
              Path("/app/testing/k6/dbguard.js")):
        if p.is_file():
            return p
    raise RuntimeError("k6 script testing/k6/dbguard.js not found")


def k6_available() -> str | None:
    return shutil.which(settings.k6_binary)


class _Run:
    def __init__(self, test_id: int, cfg: dict[str, Any]) -> None:
        self.id = test_id
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.workdir = Path(tempfile.mkdtemp(prefix=f"dbguard-k6-{test_id}-"))
        self.summary_path = self.workdir / "summary.json"
        self.points_path = self.workdir / "points.json"
        self.started = time.monotonic()
        self.stopped = False
        self.buckets: dict[int, dict[str, Any]] = defaultdict(lambda: {"lat": [], "fail": 0, "n": 0, "vus": 0})
        self._offset = 0
        self._t0: float | None = None
        self.lock = threading.Lock()

    def ingest(self) -> None:
        """Incrementally read k6 JSON output points into per-second buckets."""
        if not self.points_path.exists():
            return
        with self.lock, self.points_path.open() as fh:
            fh.seek(self._offset)
            while True:
                line = fh.readline()
                if not line or not line.endswith("\n"):
                    break
                self._offset = fh.tell()
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") != "Point":
                    continue
                m, d = obj.get("metric"), obj["data"]
                if m not in ("http_req_duration", "http_req_failed", "vus"):
                    continue
                ts = datetime.fromisoformat(d["time"]).timestamp()
                if self._t0 is None:
                    self._t0 = ts
                sec = int(ts - self._t0)
                b = self.buckets[sec]
                if m == "http_req_duration":
                    b["lat"].append(d["value"])
                    b["n"] += 1
                elif m == "http_req_failed":
                    b["fail"] += int(d["value"])
                else:
                    b["vus"] = max(b["vus"], int(d["value"]))

    def timeline(self) -> list[dict[str, Any]]:
        with self.lock:
            out = []
            last_vus = 0
            for sec in sorted(self.buckets):
                b = self.buckets[sec]
                last_vus = b["vus"] or last_vus     # vus is sampled ~1/s; carry the last value forward
                out.append({"t": sec, "rps": b["n"], "vus": last_vus, "errors": b["fail"],
                            "avg_ms": round(sum(b["lat"]) / len(b["lat"]), 2) if b["lat"] else None,
                            "p95_ms": round(percentile(b["lat"], 95), 2) if b["lat"] else None})
            return out


class PerformanceTestManager:
    def __init__(self) -> None:
        self.current: _Run | None = None
        self._lock = threading.Lock()

    def start(self, profile: str, label: str, vus: int, duration_s: int, think_ms: int) -> int:
        if profile not in PROFILES:
            raise ValueError(f"Unknown profile '{profile}'")
        if not 1 <= vus <= settings.k6_max_vus:
            raise ValueError(f"vus must be between 1 and {settings.k6_max_vus}")
        if not 10 <= duration_s <= settings.k6_max_duration:
            raise ValueError(f"duration_s must be between 10 and {settings.k6_max_duration}")
        if not k6_available():
            raise RuntimeError(f"k6 binary '{settings.k6_binary}' not found on PATH; install k6 "
                               "or set K6_BINARY")
        script = _script_path()
        with self._lock:
            if self.current is not None:
                raise RuntimeError("A performance test is already running")
            with engine.connect() as c:
                mu, mt = c.execute(text("SELECT (SELECT max(id) FROM users), (SELECT max(id) FROM transactions "
                                        "WHERE reference_code LIKE 'TRX-%')")).one()
            cfg = {"profile": profile, "vus": vus, "duration_s": duration_s, "think_ms": think_ms,
                   "target": settings.k6_target_url, "script": script.name}
            with session_scope() as db:
                row = PerformanceTest(profile=profile, label=label or "", status="running", config=cfg,
                                      started_at=datetime.now(timezone.utc), max_vus=vus)
                db.add(row)
                db.flush()
                test_id = row.id
            run = _Run(test_id, cfg)
            env = {**os.environ, "BASE_URL": settings.k6_target_url, "PROFILE": profile, "VUS": str(vus),
                   "DURATION": str(duration_s), "THINK_MS": str(think_ms), "MAX_USER": str(mu or 1),
                   "MAX_TX": str(mt or 1), "SUMMARY_PATH": str(run.summary_path),
                   "K6_NO_USAGE_REPORT": "true"}
            run.log_path = run.workdir / "k6.log"
            run.log_fh = run.log_path.open("w")
            run.proc = subprocess.Popen(
                [settings.k6_binary, "run", "--no-color", "--quiet", "--out", f"json={run.points_path}",
                 "--system-tags", "status,method,name,error,check", str(script)],
                env=env, stdout=run.log_fh, stderr=subprocess.STDOUT, start_new_session=True)
            self.current = run
        threading.Thread(target=self._watch, args=(run,), daemon=True, name=f"k6-{test_id}").start()
        log_event(log, "performance test started", test_id=test_id, **cfg)
        return test_id

    def stop(self, test_id: int) -> bool:
        run = self.current
        if not run or run.id != test_id or run.proc is None:
            return False
        run.stopped = True
        try:
            os.killpg(run.proc.pid, signal.SIGINT)   # k6 stops gracefully and still writes a summary
        except ProcessLookupError:
            pass
        return True

    def live(self, test_id: int) -> dict[str, Any] | None:
        run = self.current
        if not run or run.id != test_id:
            return None
        run.ingest()
        tl = run.timeline()
        return {"elapsed_s": round(time.monotonic() - run.started, 1), "timeline": tl[-120:],
                "requests_so_far": sum(b["rps"] for b in tl)}

    def _watch(self, run: _Run) -> None:
        hard_limit = run.cfg["duration_s"] + 60
        status, err = "completed", None
        try:
            while run.proc.poll() is None:
                run.ingest()
                if time.monotonic() - run.started > hard_limit:
                    os.killpg(run.proc.pid, signal.SIGINT)
                    time.sleep(10)
                    if run.proc.poll() is None:
                        os.killpg(run.proc.pid, signal.SIGKILL)
                    err = "Exceeded hard time limit; terminated"
                time.sleep(1)
            run.ingest()
            rc = run.proc.returncode
            if run.stopped:
                status = "stopped"
            elif rc not in (0, 99):          # 99 = thresholds crossed (test itself ran fine)
                status, err = "failed", err or f"k6 exited with code {rc}"
        except Exception as exc:  # noqa: BLE001
            status, err = "failed", str(exc)[:300]
        finally:
            run.log_fh.close()
            self._persist(run, status, err)
            self.current = None
            shutil.rmtree(run.workdir, ignore_errors=True)

    def _persist(self, run: _Run, status: str, err: str | None) -> None:
        log_tail = run.log_path.read_text()[-4000:] if run.log_path.exists() else None
        summary: dict[str, Any] = {}
        if run.summary_path.exists():
            try:
                summary = json.loads(run.summary_path.read_text())
            except json.JSONDecodeError:
                pass
        vals: dict[str, Any] = {"status": status, "finished_at": datetime.now(timezone.utc),
                                "timeline": run.timeline(), "log_tail": log_tail, "error_message": err}
        m = summary.get("metrics", {})
        if m.get("http_reqs"):
            d = m["http_req_duration"]["values"]
            failed_rate = m.get("http_req_failed", {}).get("values", {})
            total = int(m["http_reqs"]["values"]["count"])
            failed = int(failed_rate.get("passes", 0))
            vals.update({
                "total_requests": total, "failed_requests": failed, "successful_requests": total - failed,
                "avg_latency_ms": d.get("avg"), "med_latency_ms": d.get("med"), "p90_latency_ms": d.get("p(90)"),
                "p95_latency_ms": d.get("p(95)"), "p99_latency_ms": d.get("p(99)"), "max_latency_ms": d.get("max"),
                "requests_per_sec": m["http_reqs"]["values"].get("rate"),
                "error_rate": round(100.0 * failed / total, 3) if total else 0.0,
                "duration_s": round(summary.get("state", {}).get("testRunDurationMs", 0) / 1000, 2),
                "max_vus": int(m.get("vus_max", {}).get("values", {}).get("max", run.cfg["vus"])),
                "raw_summary": {"metrics": {k: v.get("values") for k, v in m.items()},
                                "root_group_checks": summary.get("root_group", {}).get("checks")},
            })
        elif status == "completed":
            vals.update({"status": "failed", "error_message": "k6 produced no summary; see log"})
        with session_scope() as db:
            db.execute(update(PerformanceTest).where(PerformanceTest.id == run.id).values(**vals))
        log_event(log, "performance test finished", test_id=run.id, status=vals["status"],
                  p95=vals.get("p95_latency_ms"), requests=vals.get("total_requests"))

    def mark_orphans(self) -> None:
        with session_scope() as db:
            db.execute(update(PerformanceTest).where(PerformanceTest.status == "running").values(
                status="failed", finished_at=datetime.now(timezone.utc),
                error_message="Interrupted: API process restarted"))


perf_manager = PerformanceTestManager()
