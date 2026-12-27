"""Honest benchmark: 10 tasks, 3 schemas, every result reported.

Most rewrites come from samerows.transforms.rewrite (what the Blue
miner produces); redundant_self_join_elimination and
window_rank_vs_correlated_count are HANDWRITTEN candidates (no miner
transform produces them yet) and are labelled as such in output.
Negative
results stay in the table. Logical work counts scan input
(rows_scanned) since the Layer 3 metric change; numbers are not
comparable to pre-Layer-3 runs and are reported as measured.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.sandbox import evaluate_rewrite, original_work
from samerows.tasks import ALLOWED_TABLES, DDL, HIDDEN_DATABASES, ORIGINAL_SQL
from samerows.transforms import rewrite

# Schema B: SaaS billing. NOT NULL on both sides of the NOT IN makes
# the NOT EXISTS rewrite provably safe; the miner checks DDL first.
BILLING_DDL = [
    "CREATE TABLE accounts (id INTEGER PRIMARY KEY, plan VARCHAR NOT NULL)",
    "CREATE TABLE subscriptions (id INTEGER PRIMARY KEY, "
    "account_id INTEGER NOT NULL, mrr DECIMAL(18,2) NOT NULL, "
    "status VARCHAR NOT NULL)",
    "CREATE TABLE churned (account_id INTEGER NOT NULL)",
]
BILLING_DB = BILLING_DDL + [
    "INSERT INTO accounts SELECT i, CASE WHEN i % 3 = 0 THEN 'pro' "
    "ELSE 'free' END FROM range(300) AS t(i)",
    "INSERT INTO subscriptions SELECT i, i % 300, (i % 89) + 1.0, "
    "CASE WHEN i % 4 = 0 THEN 'cancelled' ELSE 'active' END "
    "FROM range(6000) AS t(i)",
    "INSERT INTO churned SELECT i FROM range(0, 300, 7) AS t(i)",
]
BILLING_TABLES = {"accounts", "subscriptions", "churned"}

# Schema C: product catalogue / inventory snapshots.
CATALOG_DDL = [
    "CREATE TABLE products (id INTEGER PRIMARY KEY, "
    "category VARCHAR NOT NULL)",
    "CREATE TABLE snapshots (id INTEGER PRIMARY KEY, "
    "product_id INTEGER NOT NULL, stock INTEGER NOT NULL, "
    "day INTEGER NOT NULL)",
]
CATALOG_DB = CATALOG_DDL + [
    "INSERT INTO products SELECT i, 'cat_' || (i % 6) "
    "FROM range(200) AS t(i)",
    "INSERT INTO snapshots SELECT i, i % 200, i % 50, i % 30 "
    "FROM range(8000) AS t(i)",
]
CATALOG_TABLES = {"products", "snapshots"}


def miner(sql, ddl):
    result = rewrite(sql, ddl)
    return result["rewrite_sql"]


# (name, original, candidate, databases, allowed_tables)
TASKS = [
    ("correlated_subquery_decorrelation", ORIGINAL_SQL,
     miner(ORIGINAL_SQL, DDL), HIDDEN_DATABASES, ALLOWED_TABLES),
    ("redundant_self_join_elimination",
     """SELECT c.region, COUNT(DISTINCT o1.id) AS n
        FROM customers c
        JOIN orders o1 ON o1.customer_id = c.id
        JOIN orders o2 ON o2.customer_id = c.id
        GROUP BY c.region""",
     """SELECT c.region, COUNT(*) AS n
        FROM customers c
        JOIN orders o1 ON o1.customer_id = c.id
        GROUP BY c.region""",
     HIDDEN_DATABASES, ALLOWED_TABLES),
    ("union_all_branch_merge",
     """SELECT c.region, 'paid' AS status, SUM(o.amount) AS total
        FROM customers c JOIN orders o ON o.customer_id = c.id
        WHERE o.status = 'paid' GROUP BY c.region
        UNION ALL
        SELECT c.region, 'open', SUM(o.amount)
        FROM customers c JOIN orders o ON o.customer_id = c.id
        WHERE o.status = 'open' GROUP BY c.region""",
     None, HIDDEN_DATABASES, ALLOWED_TABLES),
    ("preaggregation_before_join",
     """SELECT c.region, SUM(o.amount) AS total, COUNT(*) AS n
        FROM customers c JOIN orders o ON o.customer_id = c.id
        WHERE o.status = 'paid'
        GROUP BY c.region""",
     None, HIDDEN_DATABASES, ALLOWED_TABLES),
    ("having_to_where_pushdown",
     """SELECT region, COUNT(*) AS n FROM customers
        GROUP BY region HAVING region <> 'region_0' AND COUNT(*) > 1""",
     None, HIDDEN_DATABASES, ALLOWED_TABLES),
    ("or_equalities_to_in",
     """SELECT c.region, COUNT(*) AS n FROM customers c
        JOIN orders o ON o.customer_id = c.id
        WHERE o.status = 'paid' OR o.status = 'open'
        GROUP BY c.region""",
     None, HIDDEN_DATABASES, ALLOWED_TABLES),
    ("distinct_removal_with_group_by",
     """SELECT DISTINCT region, COUNT(*) AS n FROM customers
        GROUP BY region""",
     None, HIDDEN_DATABASES, ALLOWED_TABLES),
    ("in_to_exists_billing",
     """SELECT a.plan, COUNT(*) AS n FROM accounts a
        WHERE a.id IN (SELECT account_id FROM subscriptions
                       WHERE status = 'active')
        GROUP BY a.plan""",
     None, [BILLING_DB], BILLING_TABLES),
    ("not_in_to_not_exists_billing",
     """SELECT a.plan, COUNT(*) AS n FROM accounts a
        WHERE a.id NOT IN (SELECT account_id FROM churned)
        GROUP BY a.plan""",
     None, [BILLING_DB], BILLING_TABLES),
    ("window_rank_vs_correlated_count",
     """SELECT p.category, s.stock,
               (SELECT COUNT(*) FROM snapshots s2
                WHERE s2.product_id = s.product_id
                  AND s2.day > s.day) AS newer
        FROM products p JOIN snapshots s ON s.product_id = p.id""",
     """SELECT category, stock, newer FROM (
            SELECT p.category AS category, s.stock AS stock,
                   RANK() OVER (PARTITION BY s.product_id
                                ORDER BY s.day DESC) - 1 AS newer,
                   s.id AS sid
            FROM products p JOIN snapshots s ON s.product_id = p.id
        ) ranked""",
     [CATALOG_DB], CATALOG_TABLES),
]

# Fill miner-generated candidates where candidate is None.
# (name, original, candidate, databases, allowed, source)
_FILLED = []
for _name, _orig, _cand, _dbs, _allowed in TASKS:
    if _cand is None:
        _ddl = DDL if _allowed == ALLOWED_TABLES else (
            BILLING_DDL if _allowed == BILLING_TABLES else CATALOG_DDL)
        _cand = miner(_orig, _ddl)
        _source = "miner"
    elif _name == "correlated_subquery_decorrelation":
        _source = "miner"  # candidate is miner(ORIGINAL_SQL, DDL)
    else:
        _source = "handwritten"
    _FILLED.append((_name, _orig, _cand, _dbs, _allowed, _source))
TASKS = _FILLED


def main() -> None:
    for name, original, candidate, databases, allowed, source in TASKS:
        baseline = original_work(original, databases)
        ev = evaluate_rewrite(original, candidate, databases, allowed)
        if ev.valid:
            pct = 100 * (baseline - ev.logical_work) / baseline
            print(f"{name} [{source}]: {baseline} -> {ev.logical_work} "
                  f"logical work ({pct:.1f}% less)")
        else:
            print(f"{name} [{source}]: REJECTED {ev.reason}")
    works = {
        evaluate_rewrite(ORIGINAL_SQL, miner(ORIGINAL_SQL, DDL),
                         HIDDEN_DATABASES, ALLOWED_TABLES).logical_work
        for _ in range(5)
    }
    print(f"Determinism check (5 runs): logical work values {sorted(works)}")


if __name__ == "__main__":
    main()
