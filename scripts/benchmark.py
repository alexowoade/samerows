"""Honest benchmark: structural rewrites DuckDB's own optimizer does not do.
Reports every task, including the weak one. No cherry-picked headline."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.sandbox import evaluate_rewrite, original_work
from samerows.tasks import (
    ALLOWED_TABLES, GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)

TASKS = [
    ("correlated_subquery_to_preaggregation", ORIGINAL_SQL, GOOD_REWRITE),
    (
        "redundant_self_join_elimination",
        """
        SELECT c.region, COUNT(DISTINCT o1.id) AS n
        FROM customers c
        JOIN orders o1 ON o1.customer_id = c.id
        JOIN orders o2 ON o2.customer_id = c.id
        GROUP BY c.region
        """,
        """
        SELECT c.region, COUNT(*) AS n
        FROM customers c
        JOIN orders o1 ON o1.customer_id = c.id
        GROUP BY c.region
        """,
    ),
    (
        "union_all_to_single_pass",
        """
        SELECT c.region, 'paid' AS status, SUM(o.amount) AS total
        FROM customers c JOIN orders o ON o.customer_id = c.id
        WHERE o.status = 'paid' GROUP BY c.region
        UNION ALL
        SELECT c.region, 'open', SUM(o.amount)
        FROM customers c JOIN orders o ON o.customer_id = c.id
        WHERE o.status = 'open' GROUP BY c.region
        """,
        """
        SELECT c.region, o.status, SUM(o.amount) AS total
        FROM customers c JOIN orders o ON o.customer_id = c.id
        WHERE o.status IN ('paid', 'open')
        GROUP BY c.region, o.status
        """,
    ),
]


def main() -> None:
    for name, original, rewrite in TASKS:
        baseline = original_work(original, HIDDEN_DATABASES)
        ev = evaluate_rewrite(original, rewrite, HIDDEN_DATABASES, ALLOWED_TABLES)
        if ev.valid:
            pct = 100 * (baseline - ev.logical_work) / baseline
            print(f"{name}: {baseline} -> {ev.logical_work} logical work ({pct:.1f}% less)")
        else:
            print(f"{name}: REJECTED {ev.reason}")
    # Determinism check: same evaluation, five runs, identical work.
    works = {
        evaluate_rewrite(ORIGINAL_SQL, GOOD_REWRITE, HIDDEN_DATABASES, ALLOWED_TABLES).logical_work
        for _ in range(5)
    }
    print(f"Determinism check (5 runs): logical work values {sorted(works)}")


if __name__ == "__main__":
    main()
