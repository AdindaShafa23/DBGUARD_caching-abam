"""Seed the experimental dataset.

Usage:
    python -m app.database.seed --scale small|medium|large [--force]

Data are generated in-database with generate_series (fast, deterministic via setseed).
"""
import argparse
import logging
import time

from sqlalchemy import text

from app.core.logging import log_event, setup_logging
from app.database.session import engine

log = logging.getLogger("dbguard.seed")

SCALES = {
    #          users, products, transactions
    "small": (5_000, 500, 100_000),
    "medium": (20_000, 1_000, 400_000),
    "large": (50_000, 2_000, 1_000_000),
}

CITIES = ["Surabaya", "Jakarta", "Bandung", "Malang", "Semarang", "Yogyakarta", "Denpasar", "Medan"]
CATEGORIES = ["Books", "Electronics", "Stationery", "Software", "Apparel", "Food", "Sports", "Courseware"]


def seed(scale: str = "small", force: bool = False) -> dict:
    n_users, n_products, n_tx = SCALES[scale]
    t0 = time.perf_counter()
    with engine.begin() as conn:
        existing = conn.execute(text("SELECT count(*) FROM users")).scalar_one()
        if existing and not force:
            log_event(log, "seed skipped: data already present", users=existing)
            return {"skipped": True, "users": existing}
        conn.execute(text("SET LOCAL statement_timeout = 0"))
        conn.execute(text("TRUNCATE transaction_items, transactions, products, users RESTART IDENTITY CASCADE"))
        conn.execute(text("SELECT setseed(0.42)"))
        conn.execute(text("""
            INSERT INTO users (id, username, email, full_name, city, created_at)
            SELECT i, 'user' || i, 'user' || i || '@lab.dbguard.local', 'Lab User ' || i,
                   (CAST(:cities AS text[]))[1 + (i % 8)],
                   now() - (random() * interval '730 days')
            FROM generate_series(1, :n) AS i
        """), {"n": n_users, "cities": CITIES})
        conn.execute(text("""
            INSERT INTO products (id, sku, name, category, price, stock, created_at)
            SELECT i, 'SKU-' || lpad(i::text, 6, '0'), 'Product ' || i,
                   (CAST(:cats AS text[]))[1 + (i % 8)],
                   round((5 + random() * 495)::numeric, 2), (random() * 1000)::int,
                   now() - (random() * interval '730 days')
            FROM generate_series(1, :n) AS i
        """), {"n": n_products, "cats": CATEGORIES})
        conn.execute(text("""
            INSERT INTO transactions (id, user_id, reference_code, status, channel, total_amount,
                                      created_at, updated_at)
            SELECT i, 1 + (random() * (:nu - 1))::bigint,
                   'TRX-' || upper(substr(md5(i::text), 1, 12)),
                   (ARRAY['PAID','PAID','PAID','PAID','PENDING','FAILED','REFUNDED'])[1 + (random()*6)::int],
                   (ARRAY['web','mobile','api'])[1 + (random()*2)::int],
                   0, ts, ts
            FROM (SELECT i, now() - (random() * interval '365 days') AS ts
                  FROM generate_series(1, :n) AS i) s
        """), {"n": n_tx, "nu": n_users})
        conn.execute(text("""
            INSERT INTO transaction_items (transaction_id, product_id, quantity, unit_price)
            SELECT t.i, 1 + (random() * (:np - 1))::bigint, 1 + (random() * 4)::int,
                   round((5 + random() * 495)::numeric, 2)
            FROM generate_series(1, :n) AS t(i), generate_series(1, 1 + (t.i % 4)) AS k
        """), {"n": n_tx, "np": n_products})
        conn.execute(text("""
            UPDATE transactions t SET total_amount = s.total
            FROM (SELECT transaction_id, sum(quantity * unit_price) AS total
                  FROM transaction_items GROUP BY transaction_id) s
            WHERE s.transaction_id = t.id
        """))
        for tbl in ("users", "products", "transactions", "transaction_items"):
            conn.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), (SELECT max(id) FROM {tbl}))"))
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("ANALYZE users, products, transactions, transaction_items"))
        counts = {t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
                  for t in ("users", "products", "transactions", "transaction_items")}
    elapsed = round(time.perf_counter() - t0, 2)
    log_event(log, "seed complete", scale=scale, elapsed_s=elapsed, **counts)
    return {"skipped": False, "scale": scale, "elapsed_s": elapsed, **counts}


def main() -> None:
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--scale", choices=list(SCALES), default="small")
    p.add_argument("--force", action="store_true", help="truncate and regenerate business tables")
    args = p.parse_args()
    seed(args.scale, args.force)


if __name__ == "__main__":
    main()
