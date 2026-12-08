"""Parse EXPLAIN (FORMAT JSON) output and derive rule-based recommendations."""
from __future__ import annotations

import re
from typing import Any

_COL_IN_FILTER = re.compile(r"\(?([a-z_][a-z0-9_]*)\)?(?:::\w+)?\s*(?:=|>=|<=|>|<|~~)", re.I)


def walk(node: dict[str, Any], depth: int = 0, out: list | None = None) -> list[dict[str, Any]]:
    out = [] if out is None else out
    out.append({
        "depth": depth,
        "node_type": node.get("Node Type"),
        "relation": node.get("Relation Name"),
        "alias": node.get("Alias"),
        "index_name": node.get("Index Name"),
        "join_type": node.get("Join Type"),
        "startup_cost": node.get("Startup Cost"),
        "total_cost": node.get("Total Cost"),
        "plan_rows": node.get("Plan Rows"),
        "actual_rows": node.get("Actual Rows"),
        "actual_total_time": node.get("Actual Total Time"),
        "loops": node.get("Actual Loops"),
        "filter": node.get("Filter") or node.get("Index Cond") or node.get("Hash Cond")
                  or node.get("Recheck Cond"),
        "rows_removed_by_filter": node.get("Rows Removed by Filter"),
        "sort_key": node.get("Sort Key"),
        "sort_method": node.get("Sort Method"),
        "sort_space_type": node.get("Sort Space Type"),
        "hash_batches": node.get("Hash Batches"),
        "workers": node.get("Workers Launched"),
        "shared_hit": node.get("Shared Hit Blocks"),
        "shared_read": node.get("Shared Read Blocks"),
        "temp_written": node.get("Temp Written Blocks"),
    })
    for child in node.get("Plans", []) or []:
        walk(child, depth + 1, out)
    return out


def summarize(explain_json: list[dict[str, Any]]) -> dict[str, Any]:
    root = explain_json[0]
    plan = root["Plan"]
    nodes = walk(plan)
    seq = [n for n in nodes if n["node_type"] == "Seq Scan"]
    idx = [n for n in nodes if n["node_type"] in ("Index Scan", "Index Only Scan", "Bitmap Index Scan")]
    misest = 0.0
    for n in nodes:
        if n["actual_rows"] is not None and n["plan_rows"]:
            a = max(n["actual_rows"] * (n["loops"] or 1), 1)
            e = max(n["plan_rows"] * (n["loops"] or 1), 1)
            misest = max(misest, a / e, e / a)
    return {
        "node_types": sorted({n["node_type"] for n in nodes}),
        "nodes": nodes,
        "seq_scans": [{"relation": n["relation"], "filter": n["filter"],
                       "rows_removed": n["rows_removed_by_filter"], "actual_rows": n["actual_rows"]}
                      for n in seq],
        "indexes_used": sorted({n["index_name"] for n in idx if n["index_name"]}),
        "uses_index": bool(idx),
        "disk_sorts": [n["sort_method"] for n in nodes if n["sort_space_type"] == "Disk"],
        "max_row_misestimate": round(misest, 1) if misest else None,
        "total_cost": plan.get("Total Cost"),
        "actual_rows": plan.get("Actual Rows"),
        "planning_ms": root.get("Planning Time"),
        "execution_ms": root.get("Execution Time"),
    }


def recommend(summary: dict[str, Any], sql: str, slow_threshold_ms: float) -> list[dict[str, str]]:
    recs: list[dict[str, str]] = []
    analyzed = summary.get("execution_ms") is not None
    for s in summary["seq_scans"]:
        removed = s.get("rows_removed") or 0
        kept = s.get("actual_rows") or 0
        if s.get("filter") and (removed > 10_000 and kept < max(1, removed) * 0.05 or
                                (not analyzed and s["relation"] in ("transactions", "transaction_items"))):
            cols = sorted({c for c in _COL_IN_FILTER.findall(s["filter"] or "")
                           if c.lower() not in ("now", "and", "or")})
            recs.append({
                "severity": "high", "title": f"Selective filter answered by a sequential scan on {s['relation']}",
                "detail": (f"The scan read the whole table and discarded {removed:,} rows to return {kept:,}. "
                           if analyzed else "The planner chose a full-table scan for a filtered read. ")
                          + (f"An index on ({', '.join(cols)}) may let PostgreSQL read only matching rows. "
                             if cols else "")
                          + "Verify with EXPLAIN ANALYZE after creating it; for low-selectivity filters "
                            "the planner may still correctly prefer a sequential scan."})
    if summary["disk_sorts"]:
        recs.append({"severity": "medium", "title": "Sort spilled to disk",
                     "detail": "The sort did not fit in work_mem and used temporary files "
                               f"({', '.join(summary['disk_sorts'])}). Reduce the sorted set, add an index "
                               "matching the ORDER BY, or raise work_mem for this workload."})
    for n in summary["nodes"]:
        if (n.get("hash_batches") or 1) > 1:
            recs.append({"severity": "medium", "title": "Hash join used multiple batches",
                         "detail": f"Hash node used {n['hash_batches']} batches (spilled to disk). "
                                   "More work_mem or a more selective join input would keep it in memory."})
            break
    if (summary.get("max_row_misestimate") or 0) >= 10:
        recs.append({"severity": "medium", "title": "Row estimates are far from actual rows",
                     "detail": f"Worst estimate was off by {summary['max_row_misestimate']}x. Run ANALYZE on the "
                               "involved tables or add extended statistics for correlated columns."})
    if re.search(r"\bOFFSET\b", sql, re.I):
        recs.append({"severity": "low", "title": "OFFSET pagination",
                     "detail": "Large OFFSET values force PostgreSQL to produce and discard rows. Keyset "
                               "pagination (WHERE (sort_key, id) < (:last_key, :last_id)) scales better."})
    for n in summary["nodes"]:
        if n["node_type"] == "Nested Loop" and (n.get("actual_rows") or 0) > 50_000:
            recs.append({"severity": "medium", "title": "Large nested loop",
                         "detail": "A nested loop produced many rows; check that the inner side is indexed "
                                   "on the join key or that a hash/merge join is possible."})
            break
    exe = summary.get("execution_ms")
    if exe is not None and exe >= slow_threshold_ms and not recs:
        recs.append({"severity": "medium", "title": "Query exceeds the slow-query threshold",
                     "detail": f"Execution took {exe:.0f} ms. The plan has no obvious single fix; consider "
                               "pre-aggregating (materialized view) or running it off-peak / on a replica, "
                               "as with the original warehouse-sync workload."})
    if not recs:
        recs.append({"severity": "info", "title": "No obvious plan problems",
                     "detail": "The plan uses appropriate access paths for this data volume."})
    return recs
