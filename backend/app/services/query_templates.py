"""Allow-listed, parameterized query templates.

Users can only pick a template id and bounded parameters; arbitrary SQL is never executed.
All templates are read-only SELECTs over the synthetic business tables.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Param:
    name: str
    kind: str            # int | str | choice
    default: Any
    min: int | None = None
    max: int | None = None
    choices: tuple[str, ...] = ()
    label: str = ""


@dataclass(frozen=True)
class QueryTemplate:
    id: str
    name: str
    pattern: str
    description: str
    sql: str
    params: tuple[Param, ...] = field(default_factory=tuple)
    heavy: bool = True

    def bind(self, raw: dict[str, Any] | None) -> dict[str, Any]:
        raw = raw or {}
        out: dict[str, Any] = {}
        for p in self.params:
            v = raw.get(p.name, p.default)
            if p.kind == "int":
                try:
                    v = int(v)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Parameter '{p.name}' must be an integer") from exc
                if (p.min is not None and v < p.min) or (p.max is not None and v > p.max):
                    raise ValueError(f"Parameter '{p.name}' must be between {p.min} and {p.max}")
            elif p.kind == "choice":
                if v not in p.choices:
                    raise ValueError(f"Parameter '{p.name}' must be one of {list(p.choices)}")
            elif p.kind == "str":
                v = str(v)
                if not (1 <= len(v) <= 40) or not all(c.isalnum() or c in "-_" for c in v):
                    raise ValueError(f"Parameter '{p.name}' must be 1-40 chars [A-Za-z0-9-_]")
            out[p.name] = v
        unknown = set(raw) - {p.name for p in self.params}
        if unknown:
            raise ValueError(f"Unknown parameter(s): {sorted(unknown)}")
        return out

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "pattern": self.pattern,
                "description": self.description, "sql": " ".join(self.sql.split()),
                "heavy": self.heavy,
                "params": [{"name": p.name, "kind": p.kind, "default": p.default, "min": p.min,
                            "max": p.max, "choices": list(p.choices), "label": p.label or p.name}
                           for p in self.params]}


CATEGORIES = ("Books", "Electronics", "Stationery", "Software", "Apparel", "Food", "Sports", "Courseware")
STATUSES = ("PAID", "PENDING", "FAILED", "REFUNDED")

TEMPLATES: dict[str, QueryTemplate] = {t.id: t for t in [
    QueryTemplate(
        id="revenue_by_category_month",
        name="Revenue by category per month",
        pattern="Multi-table JOIN + aggregation",
        description="Data-warehouse style sync query: joins transactions, items and products and "
                    "aggregates revenue per category per month over a time window.",
        sql="""
            SELECT p.category, date_trunc('month', t.created_at) AS month,
                   count(DISTINCT t.id) AS orders, sum(i.quantity * i.unit_price) AS revenue
            FROM transactions t
            JOIN transaction_items i ON i.transaction_id = t.id
            JOIN products p ON p.id = i.product_id
            WHERE t.status = 'PAID' AND t.created_at >= now() - make_interval(days => :days)
            GROUP BY p.category, month ORDER BY month, revenue DESC
        """,
        params=(Param("days", "int", 180, 1, 365, label="Window (days)"),),
    ),
    QueryTemplate(
        id="top_customers",
        name="Top customers by spend",
        pattern="GROUP BY + sort",
        description="Aggregates spend per user across all paid transactions and sorts the result.",
        sql="""
            SELECT u.id, u.username, u.city, count(t.id) AS orders, sum(t.total_amount) AS spend
            FROM users u JOIN transactions t ON t.user_id = u.id
            WHERE t.status = 'PAID'
            GROUP BY u.id ORDER BY spend DESC LIMIT :limit
        """,
        params=(Param("limit", "int", 50, 1, 1000, label="Top N"),),
    ),
    QueryTemplate(
        id="product_sales_ranking",
        name="Product sales ranking in category",
        pattern="JOIN + GROUP BY + sort",
        description="Ranks every product of a category by units sold.",
        sql="""
            SELECT p.sku, p.name, sum(i.quantity) AS units, sum(i.quantity * i.unit_price) AS revenue
            FROM transaction_items i JOIN products p ON p.id = i.product_id
            WHERE p.category = :category
            GROUP BY p.id ORDER BY units DESC LIMIT 100
        """,
        params=(Param("category", "choice", "Electronics", choices=CATEGORIES, label="Category"),),
    ),
    QueryTemplate(
        id="large_sort_recent",
        name="Large sort of transactions",
        pattern="Sorting a large result",
        description="Sorts a large filtered set of transactions by amount (may spill to disk).",
        sql="""
            SELECT id, reference_code, user_id, total_amount, created_at
            FROM transactions WHERE created_at >= now() - make_interval(days => :days)
            ORDER BY total_amount DESC, created_at OFFSET :offset LIMIT 100
        """,
        params=(Param("days", "int", 365, 1, 365, label="Window (days)"),
                Param("offset", "int", 10000, 0, 100000, label="Offset")),
    ),
    QueryTemplate(
        id="status_window_filter",
        name="Failed transactions in window",
        pattern="Large dataset filtering",
        description="Filters transactions by status and a recent time window and counts them per channel.",
        sql="""
            SELECT channel, count(*) AS n, sum(total_amount) AS amount
            FROM transactions
            WHERE status = :status AND created_at >= now() - make_interval(days => :days)
            GROUP BY channel
        """,
        params=(Param("status", "choice", "FAILED", choices=STATUSES, label="Status"),
                Param("days", "int", 30, 1, 365, label="Window (days)")),
    ),
    QueryTemplate(
        id="lookup_by_reference",
        name="Transaction lookup by reference code",
        pattern="Point lookup on unindexed column",
        description="Payment-callback style lookup. reference_code has no index by default, so this "
                    "is the target of the optimization experiment.",
        sql="""
            SELECT t.id, t.reference_code, t.status, t.total_amount, t.created_at, u.username
            FROM transactions t JOIN users u ON u.id = t.user_id
            WHERE t.reference_code = :reference
        """,
        params=(Param("reference", "str", "TRX-C4CA4238A0B9", label="Reference code"),),
        heavy=False,
    ),
]}


def get_template(template_id: str) -> QueryTemplate:
    try:
        return TEMPLATES[template_id]
    except KeyError as exc:
        raise ValueError(f"Unknown query template '{template_id}'") from exc
