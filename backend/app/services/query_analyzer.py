"""EXPLAIN / EXPLAIN ANALYZE of allow-listed templates and the index optimization experiment."""
from __future__ import annotations

import json
import logging
import statistics
import threading
from typing import Any

from sqlalchemy import text

from app.core.logging import log_event
from app.database.session import engine, session_scope
from app.models import OptimizationComparison, QueryAnalysis
from app.services.plan_parser import recommend, summarize
from app.services.query_templates import get_template
from app.services.settings_service import get_thresholds

log = logging.getLogger("dbguard.query")


def _explain(sql: str, params: dict[str, Any], run_analyze: bool) -> list[dict[str, Any]]:
    """Run EXPLAIN inside a READ ONLY transaction with a statement timeout.

    EXPLAIN ANALYZE executes the statement; templates are SELECT-only and the READ ONLY
    transaction guarantees no writes even if a template were changed by mistake.
    """
    opts = "ANALYZE, BUFFERS, FORMAT JSON" if run_analyze else "FORMAT JSON"
    timeout = int(get_thresholds()["statement_timeout_ms"])
    with engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {timeout}"))
            raw = conn.execute(text(f"EXPLAIN ({opts}) {sql}"), params).scalar_one()
    return raw if isinstance(raw, list) else json.loads(raw)


def analyze(template_id: str, raw_params: dict[str, Any] | None, run_analyze: bool = True,
            context: str = "manual") -> dict[str, Any]:
    tpl = get_template(template_id)
    params = tpl.bind(raw_params)
    try:
        plan = _explain(tpl.sql, params, run_analyze)
        summary = summarize(plan)
        recs = recommend(summary, tpl.sql, get_thresholds()["slow_query_warning_s"] * 1000)
        row = QueryAnalysis(template_id=tpl.id, params=params, analyzed=run_analyze, context=context,
                            execution_ms=summary["execution_ms"], planning_ms=summary["planning_ms"],
                            total_cost=summary["total_cost"], rows_returned=summary["actual_rows"],
                            plan=plan[0], summary=summary, recommendations=recs)
    except Exception as exc:  # noqa: BLE001
        row = QueryAnalysis(template_id=tpl.id, params=params, analyzed=run_analyze, context=context,
                            error_message=f"{type(exc).__name__}: {str(exc).splitlines()[0][:400]}")
    with session_scope() as db:
        db.add(row)
        db.flush()
        out = serialize(row)
    if row.error_message:
        raise RuntimeError(row.error_message)
    return out


def serialize(r: QueryAnalysis, include_plan: bool = True) -> dict[str, Any]:
    d = {"id": r.id, "created_at": r.created_at, "template_id": r.template_id, "params": r.params,
         "analyzed": r.analyzed, "context": r.context, "execution_ms": r.execution_ms,
         "planning_ms": r.planning_ms, "total_cost": r.total_cost, "rows_returned": r.rows_returned,
         "recommendations": r.recommendations, "error_message": r.error_message,
         "summary": {k: v for k, v in (r.summary or {}).items() if include_plan or k != "nodes"}}
    if include_plan:
        d["plan"] = r.plan
    return d


# ------------------------------------------------------- optimization experiment
OPTIMIZATION_CASES: dict[str, dict[str, Any]] = {
    "reference_lookup_index": {
        "title": "Index for payment reference lookup",
        "template_id": "lookup_by_reference",
        "index_name": "idx_demo_transactions_reference_code",
        "index_ddl": "CREATE INDEX idx_demo_transactions_reference_code ON transactions (reference_code)",
        "table": "transactions",
        "explanation": "Payment callbacks look a transaction up by its reference code. Without an index "
                       "PostgreSQL must scan every transaction row; a B-tree index turns it into a point lookup.",
    },
    "failed_window_index": {
        "title": "Composite index for status + time-window filter",
        "template_id": "status_window_filter",
        "index_name": "idx_demo_transactions_status_created",
        "index_ddl": "CREATE INDEX idx_demo_transactions_status_created ON transactions (status, created_at)",
        "table": "transactions",
        "explanation": "Reporting on recent FAILED transactions filters on status and created_at together. "
                       "A composite index can satisfy both predicates; for broad windows the planner may "
                       "still prefer a sequential scan, which this experiment will show honestly.",
    },
}
_opt_lock = threading.Lock()


def index_exists(name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT 1 FROM pg_indexes WHERE indexname = :n"), {"n": name}).first())


def cases_status() -> list[dict[str, Any]]:
    return [{"id": k, **{x: v[x] for x in ("title", "template_id", "index_name", "index_ddl", "explanation")},
             "index_present": index_exists(v["index_name"])} for k, v in OPTIMIZATION_CASES.items()]


def _ddl(sql: str) -> None:
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("SET lock_timeout = '5s'"))
        conn.execute(text("SET statement_timeout = '300s'"))
        conn.execute(text(sql))


def _measure(tpl, params: dict[str, Any], samples: int) -> tuple[list[float], list[dict[str, Any]]]:
    _explain(tpl.sql, params, True)  # warm-up (cache) run, not counted
    times, plans = [], []
    for _ in range(samples):
        p = _explain(tpl.sql, params, True)
        times.append(round(p[0]["Execution Time"], 3))
        plans.append(p)
    return times, plans


def run_case(case_id: str, raw_params: dict[str, Any] | None, samples: int = 5,
             keep_index: bool = True) -> dict[str, Any]:
    if case_id not in OPTIMIZATION_CASES:
        raise ValueError(f"Unknown optimization case '{case_id}'")
    if not 1 <= samples <= 20:
        raise ValueError("samples must be between 1 and 20")
    case = OPTIMIZATION_CASES[case_id]
    tpl = get_template(case["template_id"])
    params = tpl.bind(raw_params)
    if not _opt_lock.acquire(blocking=False):
        raise RuntimeError("Another optimization experiment is running")
    try:
        _ddl(f"DROP INDEX IF EXISTS {case['index_name']}")
        _ddl(f"ANALYZE {case['table']}")
        before_times, before_plans = _measure(tpl, params, samples)
        _ddl(case["index_ddl"])
        _ddl(f"ANALYZE {case['table']}")
        after_times, after_plans = _measure(tpl, params, samples)
        if not keep_index:
            _ddl(f"DROP INDEX IF EXISTS {case['index_name']}")

        thr = get_thresholds()["slow_query_warning_s"] * 1000
        analyses = []
        with session_scope() as db:
            for ctx, plans in (("before", before_plans), ("after", after_plans)):
                s = summarize(plans[-1])
                a = QueryAnalysis(template_id=tpl.id, params=params, analyzed=True, context=ctx,
                                  execution_ms=s["execution_ms"], planning_ms=s["planning_ms"],
                                  total_cost=s["total_cost"], rows_returned=s["actual_rows"],
                                  plan=plans[-1][0], summary=s, recommendations=recommend(s, tpl.sql, thr))
                db.add(a)
                analyses.append(a)
            db.flush()
            b_med, a_med = statistics.median(before_times), statistics.median(after_times)
            used = case["index_name"] in analyses[1].summary.get("indexes_used", [])
            improvement = round((b_med - a_med) / b_med * 100, 2) if b_med > 0 else None
            notes = None
            if not used:
                notes = ("The planner did not use the new index for these parameters; the measured "
                         "difference is not attributable to the index.")
            cmp_row = OptimizationComparison(
                case_id=case_id, params=params, before_analysis_id=analyses[0].id,
                after_analysis_id=analyses[1].id, before_ms=b_med, after_ms=a_med,
                before_samples=before_times, after_samples=after_times, improvement_pct=improvement,
                index_name=case["index_name"], index_used_after=used, notes=notes)
            db.add(cmp_row)
            db.flush()
            result = serialize_comparison(cmp_row, analyses[0], analyses[1])
        log_event(log, "optimization experiment", case=case_id, before_ms=b_med, after_ms=a_med,
                  improvement_pct=improvement, index_used=used)
        return result
    finally:
        _opt_lock.release()


def drop_case_index(case_id: str) -> None:
    if case_id not in OPTIMIZATION_CASES:
        raise ValueError(f"Unknown optimization case '{case_id}'")
    _ddl(f"DROP INDEX IF EXISTS {OPTIMIZATION_CASES[case_id]['index_name']}")
    _ddl(f"ANALYZE {OPTIMIZATION_CASES[case_id]['table']}")


def serialize_comparison(c: OptimizationComparison, before: QueryAnalysis | None = None,
                         after: QueryAnalysis | None = None) -> dict[str, Any]:
    d = {"id": c.id, "created_at": c.created_at, "case_id": c.case_id, "params": c.params,
         "before_ms": c.before_ms, "after_ms": c.after_ms, "before_samples": c.before_samples,
         "after_samples": c.after_samples, "improvement_pct": c.improvement_pct,
         "speedup": round(c.before_ms / c.after_ms, 1) if c.before_ms and c.after_ms else None,
         "index_name": c.index_name, "index_used_after": c.index_used_after, "notes": c.notes,
         "before_analysis_id": c.before_analysis_id, "after_analysis_id": c.after_analysis_id}
    if before is not None and after is not None:
        d["before"] = serialize(before)
        d["after"] = serialize(after)
    return d
