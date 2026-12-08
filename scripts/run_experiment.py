#!/usr/bin/env python3
"""Reproducible end-to-end experiment through the DBGuard API (stdlib only).

Sequence:
  1. reset the optimization index (unoptimized starting state)
  2. k6 baseline  -> normal performance
  3. k6 load      -> progressive workload
  4. k6 spike     -> sudden demand, BEFORE optimization
  5. optimization experiment (EXPLAIN ANALYZE before/after CREATE INDEX)
  6. k6 spike     -> same spike, AFTER optimization
  7. print a comparison and write it to testing/reports/

Usage: python3 scripts/run_experiment.py [--api http://localhost:8000] [--vus 60] [--duration 60]
"""
import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path


def call(api, method, path, body=None):
    req = urllib.request.Request(f"{api}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} -> HTTP {e.code}: {e.read().decode()[:300]}")


def run_k6(api, profile, vus, duration, label):
    t = call(api, "POST", "/api/performance-tests/start",
             {"profile": profile, "vus": vus, "duration_s": duration, "think_ms": 100, "label": label})
    print(f"  k6 {profile:<8} #{t['id']} '{label}' started ({vus} VUs, {duration}s)")
    while True:
        time.sleep(5)
        t = call(api, "GET", f"/api/performance-tests/{t['id']}")
        if t["status"] != "running":
            break
    print(f"    -> {t['status']}: {t['total_requests']} req, {t['requests_per_sec']:.1f} req/s, "
          f"avg {t['avg_latency_ms']:.1f} ms, p95 {t['p95_latency_ms']:.1f} ms, "
          f"p99 {t['p99_latency_ms']:.1f} ms, errors {t['error_rate']:.2f}%")
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--vus", type=int, default=60)
    ap.add_argument("--duration", type=int, default=60)
    a = ap.parse_args()
    print("DBGuard experiment @", a.api)
    call(a.api, "POST", "/api/queries/optimizations/reference_lookup_index/reset")
    print("1. index reset: reference_code is unindexed")
    tests = [run_k6(a.api, "baseline", 10, a.duration, "baseline"),
             run_k6(a.api, "load", a.vus, a.duration, "load (before index)"),
             run_k6(a.api, "spike", a.vus, a.duration, "spike (before index)")]
    print("5. optimization experiment")
    c = call(a.api, "POST", "/api/queries/optimizations/run",
             {"case_id": "reference_lookup_index", "samples": 7, "keep_index": True})
    print(f"    -> lookup median {c['before_ms']:.3f} ms -> {c['after_ms']:.3f} ms "
          f"({c['improvement_pct']}% , index used: {c['index_used_after']})")
    tests.append(run_k6(a.api, "spike", a.vus, a.duration, "spike (after index)"))
    cmp_ = call(a.api, "GET", "/api/performance-tests/compare?ids=" + ",".join(str(t["id"]) for t in tests))
    out = Path(__file__).resolve().parents[1] / "testing" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    report = {"generated_at": stamp, "optimization": c, "comparison": cmp_}
    (out / f"experiment-{stamp}.json").write_text(json.dumps(report, indent=2, default=str))
    lines = [f"# DBGuard experiment {stamp}", "",
             f"Index experiment (reference lookup, median of 7): {c['before_ms']:.3f} ms -> {c['after_ms']:.3f} ms, "
             f"index used: {c['index_used_after']}", "",
             "| Test | Req | Req/s | Avg ms | p95 ms | p99 ms | Error % |", "|---|---|---|---|---|---|---|"]
    for t in tests:
        lines.append(f"| #{t['id']} {t['label']} | {t['total_requests']} | {t['requests_per_sec']:.1f} | "
                     f"{t['avg_latency_ms']:.1f} | {t['p95_latency_ms']:.1f} | {t['p99_latency_ms']:.1f} | "
                     f"{t['error_rate']:.2f} |")
    (out / f"experiment-{stamp}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nReport written to {out}/experiment-{stamp}.(json|md)")


if __name__ == "__main__":
    main()
