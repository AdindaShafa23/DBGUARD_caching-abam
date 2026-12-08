"""Thread-safe latency/ops accounting for a simulation run."""
from __future__ import annotations

import math
import threading
import time
from collections import Counter, deque


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return s[int(k)]
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def classify_error(exc: BaseException) -> str:
    orig = getattr(exc, "orig", None)
    base = orig or exc
    name = type(base).__name__
    msg = str(base).lower()
    if "too many clients" in msg or "remaining connection slots" in msg:
        return "TooManyConnections"
    if name == "TimeoutError" or "queuepool limit" in msg:
        return "PoolTimeout"
    return name


class RunStats:
    MAX_SAMPLES = 500_000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started = time.monotonic()
        self.ops = 0
        self.success = 0
        self.failed = 0
        self.latencies: list[float] = []
        self.window: deque[tuple[float, float]] = deque()  # (t, latency_ms)
        self.errors: Counter[str] = Counter()
        self.last_errors: deque[str] = deque(maxlen=10)
        self.active_workers = 0

    def record(self, latency_ms: float, ok: bool, error: BaseException | None = None) -> None:
        now = time.monotonic()
        with self._lock:
            self.ops += 1
            if ok:
                self.success += 1
                if len(self.latencies) < self.MAX_SAMPLES:
                    self.latencies.append(latency_ms)
                self.window.append((now, latency_ms))
            else:
                self.failed += 1
                if error is not None:
                    cls = classify_error(error)
                    self.errors[cls] += 1
                    self.last_errors.append(f"{cls}: {str(error).splitlines()[0][:200]}")
            while self.window and now - self.window[0][0] > 5.0:
                self.window.popleft()

    def worker_delta(self, d: int) -> None:
        with self._lock:
            self.active_workers += d

    def live(self) -> dict:
        now = time.monotonic()
        with self._lock:
            recent = [l for t, l in self.window if now - t <= 5.0]
            elapsed = now - self.started
            return {
                "elapsed_s": round(elapsed, 2), "active_workers": self.active_workers,
                "ops_total": self.ops, "success": self.success, "failed": self.failed,
                "ops_per_sec": round(len(recent) / min(5.0, max(elapsed, 0.001)), 2),
                "avg_latency_ms": round(sum(recent) / len(recent), 2) if recent else None,
                "p95_latency_ms": round(percentile(recent, 95), 2) if recent else None,
                "errors": dict(self.errors), "last_errors": list(self.last_errors),
            }

    def final(self) -> dict:
        with self._lock:
            lat = list(self.latencies)
            elapsed = time.monotonic() - self.started

            def r(v):
                return round(v, 3) if v is not None else None
            return {
                "total_ops": self.ops, "success_ops": self.success, "failed_ops": self.failed,
                "avg_latency_ms": r(sum(lat) / len(lat)) if lat else None,
                "p50_latency_ms": r(percentile(lat, 50)), "p95_latency_ms": r(percentile(lat, 95)),
                "p99_latency_ms": r(percentile(lat, 99)), "max_latency_ms": r(max(lat)) if lat else None,
                "throughput_ops": r(self.success / elapsed) if elapsed > 0 else None,
                "errors": dict(self.errors),
            }
