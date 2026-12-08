"""Workload API: realistic application endpoints used as the k6 performance-test target.

Each request performs one database operation through its own bounded pool ('dbguard-workload'),
so load on these endpoints behaves like an application tier in front of PostgreSQL.
"""
from __future__ import annotations

import random

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import exc as sa_exc
from sqlalchemy import text

from app.database.session import make_engine
from app.monitoring import metrics as pm
from app.schemas.schemas import CheckoutRequest
from app.services.query_templates import CATEGORIES

router = APIRouter(prefix="/api/workload", tags=["workload"])
workload_engine = make_engine("dbguard-workload", pool_size=20, max_overflow=10, pool_timeout=5,
                              statement_timeout_ms=10000)


def _run(endpoint: str, fn):
    try:
        out = fn()
        pm.WORKLOAD_REQS.labels(endpoint, "ok").inc()
        return out
    except sa_exc.TimeoutError as exc:
        pm.WORKLOAD_REQS.labels(endpoint, "pool_timeout").inc()
        raise HTTPException(503, "Application connection pool exhausted") from exc
    except sa_exc.OperationalError as exc:
        pm.WORKLOAD_REQS.labels(endpoint, "db_error").inc()
        raise HTTPException(503, f"Database error: {str(exc.orig).splitlines()[0][:160]}") from exc
    except sa_exc.DBAPIError as exc:
        pm.WORKLOAD_REQS.labels(endpoint, "db_error").inc()
        raise HTTPException(500, f"Database error: {type(exc.orig).__name__}") from exc


@router.get("/users/{user_id}/orders")
def user_orders(user_id: int):
    def q():
        with workload_engine.connect() as c:
            rows = c.execute(text("""
                SELECT t.id, t.reference_code, t.status, t.total_amount, t.created_at, count(i.id) AS items
                FROM transactions t JOIN transaction_items i ON i.transaction_id = t.id
                WHERE t.user_id = :u GROUP BY t.id ORDER BY t.created_at DESC LIMIT 20
            """), {"u": user_id}).mappings().all()
            return {"user_id": user_id, "orders": [dict(r) for r in rows]}
    return _run("orders", q)


@router.get("/transactions/lookup")
def lookup(reference: str = Query(..., min_length=4, max_length=32, pattern=r"^[A-Z0-9-]+$")):
    def q():
        with workload_engine.connect() as c:
            row = c.execute(text("SELECT id, reference_code, status, total_amount, created_at FROM transactions "
                                 "WHERE reference_code = :r"), {"r": reference}).mappings().first()
            return {"found": row is not None, "transaction": dict(row) if row else None}
    return _run("lookup", q)


@router.get("/catalog")
def catalog(category: str = Query("Books")):
    if category not in CATEGORIES:
        raise HTTPException(422, f"category must be one of {list(CATEGORIES)}")

    def q():
        with workload_engine.connect() as c:
            rows = c.execute(text("SELECT id, sku, name, price, stock FROM products WHERE category = :c "
                                  "ORDER BY price LIMIT 50"), {"c": category}).mappings().all()
            return {"category": category, "products": [dict(r) for r in rows]}
    return _run("catalog", q)


@router.post("/checkout", status_code=201)
def checkout(req: CheckoutRequest):
    def q():
        with workload_engine.begin() as c:
            tx_id = c.execute(text("""
                INSERT INTO transactions (user_id, reference_code, status, channel, total_amount)
                SELECT id, 'K6-' || upper(substr(md5(random()::text), 1, 12)), 'PENDING', 'api', 0
                FROM users WHERE id = :u RETURNING id"""), {"u": req.user_id}).scalar_one_or_none()
            if tx_id is None:
                raise HTTPException(404, "User not found")
            total = 0.0
            for _ in range(req.items):
                pid = random.randint(1, 200)
                price = c.execute(text("UPDATE products SET stock = stock - 1 WHERE id = :p RETURNING price"),
                                  {"p": pid}).scalar_one_or_none()
                if price is None:
                    continue
                c.execute(text("INSERT INTO transaction_items (transaction_id, product_id, quantity, unit_price) "
                               "VALUES (:t, :p, 1, :pr)"), {"t": tx_id, "p": pid, "pr": price})
                total += float(price)
            c.execute(text("UPDATE transactions SET total_amount = :a WHERE id = :t"), {"a": total, "t": tx_id})
            return {"transaction_id": tx_id, "total": round(total, 2)}
    return _run("checkout", q)
