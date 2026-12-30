#!/usr/bin/env python3
"""Postgres parity check for the DuckDB logical-work metric.

Question: does SameRows' deterministic DuckDB logical-work number
(scan input + intermediate rows, see samerows/sandbox.py) track what
a real warehouse engine actually touches? This script runs the same
original/rewrite pairs as scripts/benchmark.py on Postgres with
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) and reports the Spearman
rank correlation between DuckDB logical work and, per query:

  * buffer blocks touched (root plan node's Shared + Local
    Hit/Read Blocks; TEMP tables report Local buffers and
    permanent tables Shared, so both are counted and neither
    reads as zero), and
  * execution time ("Execution Time", ms, median of --runs runs).

It also checks original and rewrite return identical rows on the
Postgres seed data, so a fast-but-wrong rewrite cannot look good.

This is OPTIONAL and read-only with respect to your database: it
creates TEMP tables (customers/orders, accounts/subscriptions/
churned, products/snapshots, mirroring the benchmark schemas and
row counts), runs inside one transaction, and rolls back. It never
writes to permanent tables.

Requirements: psycopg (v3) and a reachable Postgres via DATABASE_URL.

    pip install "psycopg[binary]"
    DATABASE_URL=postgresql://user:pass@localhost:5432/samerows_parity \
        python3 scripts/postgres_parity.py

Exit codes:
  0  measured; correlations printed (whatever they are, good or bad)
  2  not measured: psycopg missing or DATABASE_URL unset
  3  not measured: could not connect / seed failed
  1  measured partially but too few query points for a correlation,
     or a rewrite returned different rows than its original

No number is printed that was not measured in the run. If DuckDB is
unavailable, logical-work values fall back to the captured
benchmark table in docs/PROOF.md (labelled as captured in output);
the Postgres side is always measured live in the run.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Captured 19 Dec 2026, pinned duckdb 2.0.1 (docs/PROOF.md,
# "Layers 3+4" benchmark). Used only when DuckDB / the benchmark
# module cannot be imported in this environment; output says so.
CAPTURED_WORK = {
    "correlated_subquery_decorrelation": (26735, 16000),
    "redundant_self_join_elimination": (410210, 20210),
    "union_all_branch_merge": (25430, 25220),
    "preaggregation_before_join": (10211, 9549),
    "having_to_where_pushdown": (532, 532),
    "or_equalities_to_in": (30210, 26215),
    "distinct_removal_with_group_by": (630, 610),
    "in_to_exists_billing": (6979, 6979),
    "not_in_to_not_exists_billing": (1675, 1118),
    "window_rank_vs_correlated_count": (101171, 40200),
}

# Postgres seed data mirroring scripts/benchmark.py schemas/scales.
# TEMP tables only; the transaction is rolled back at the end.
SEED_SQL = [
    "CREATE TEMP TABLE customers (id INTEGER PRIMARY KEY, "
    "region VARCHAR NOT NULL)",
    "CREATE TEMP TABLE orders (id INTEGER PRIMARY KEY, "
    "customer_id INTEGER NOT NULL, amount DOUBLE PRECISION NOT NULL, "
    "status VARCHAR NOT NULL)",
    "INSERT INTO customers SELECT i, 'region_' || (i % 5) "
    "FROM generate_series(0, 199) AS i",
    "INSERT INTO orders SELECT i, i % 200, (i % 97) + 0.5, "
    "CASE WHEN i % 3 = 0 THEN 'paid' ELSE 'open' END "
    "FROM generate_series(0, 4999) AS i",
    "CREATE TEMP TABLE accounts (id INTEGER PRIMARY KEY, "
    "plan VARCHAR NOT NULL)",
    "CREATE TEMP TABLE subscriptions (id INTEGER PRIMARY KEY, "
    "account_id INTEGER NOT NULL, mrr DOUBLE PRECISION NOT NULL, "
    "status VARCHAR NOT NULL)",
    "CREATE TEMP TABLE churned (account_id INTEGER NOT NULL)",
    "INSERT INTO accounts SELECT i, CASE WHEN i % 3 = 0 THEN 'pro' "
    "ELSE 'free' END FROM generate_series(0, 299) AS i",
    "INSERT INTO subscriptions SELECT i, i % 300, (i % 89) + 1.0, "
    "CASE WHEN i % 4 = 0 THEN 'cancelled' ELSE 'active' END "
    "FROM generate_series(0, 5999) AS i",
    "INSERT INTO churned SELECT i FROM generate_series(0, 299, 7) AS i",
    "CREATE TEMP TABLE products (id INTEGER PRIMARY KEY, "
    "category VARCHAR NOT NULL)",
    "CREATE TEMP TABLE snapshots (id INTEGER PRIMARY KEY, "
    "product_id INTEGER NOT NULL, stock INTEGER NOT NULL, "
    "day INTEGER NOT NULL)",
    "INSERT INTO products SELECT i, 'cat_' || (i % 6) "
    "FROM generate_series(0, 199) AS i",
    "INSERT INTO snapshots SELECT i, i % 200, i % 50, i % 30 "
    "FROM generate_series(0, 7999) AS i",
    "ANALYZE customers", "ANALYZE orders", "ANALYZE accounts",
    "ANALYZE subscriptions", "ANALYZE churned", "ANALYZE products",
    "ANALYZE snapshots",
]


def load_benchmark_tasks():
    """Return [(name, original_sql, rewrite_sql)] from benchmark.py.

    Importing benchmark pulls in DuckDB via samerows.sandbox; if that
    fails we still need the SQL pairs, so fall back to parsing is not
    attempted: the caller reports honestly instead.
    """
    spec = importlib.util.spec_from_file_location(
        "samerows_benchmark", ROOT / "scripts" / "benchmark.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return [(name, orig, cand)
            for name, orig, cand, _dbs, _allowed, _source in module.TASKS]


def duckdb_work():
    """{task: (original_work, rewrite_work)} measured, or captured."""
    try:
        spec = importlib.util.spec_from_file_location(
            "samerows_benchmark", ROOT / "scripts" / "benchmark.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from samerows.sandbox import evaluate_rewrite, original_work
        work = {}
        for name, orig, cand, dbs, allowed, _source in module.TASKS:
            ev = evaluate_rewrite(orig, cand, dbs, allowed)
            if ev.valid:
                work[name] = (original_work(orig, dbs), ev.logical_work)
        if work:
            return work, "measured in this run (DuckDB)"
    except Exception as exc:  # duckdb missing etc: captured fallback
        print(f"note: DuckDB logical work not measured here ({exc}); "
              "using captured values from docs/PROOF.md "
              "(19 Dec 2026, duckdb 2.0.1)", file=sys.stderr)
    return dict(CAPTURED_WORK), "captured 19 Dec 2026 (docs/PROOF.md)"


def ranks(values):
    """Average ranks (1-based), ties share the mean rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        mean_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            out[order[k]] = mean_rank
        i = j + 1
    return out


def spearman(xs, ys):
    """Spearman rho via Pearson correlation of average ranks."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx)
           * sum((b - my) ** 2 for b in ry)) ** 0.5
    if den == 0:
        return None
    return num / den


def explain(cur, sql):
    cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)
    plan = cur.fetchone()[0]
    if isinstance(plan, str):
        plan = json.loads(plan)
    root = plan[0]["Plan"]
    # Root node buffer counts are cumulative for the whole query;
    # summing child nodes would double-count.
    blocks = sum(root.get(k, 0) for k in (
        "Shared Hit Blocks", "Shared Read Blocks",
        "Local Hit Blocks", "Local Read Blocks"))
    return blocks, float(plan[0]["Execution Time"])


def rows_of(cur, sql):
    cur.execute(sql)
    return sorted(repr(row) for row in cur.fetchall())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3,
                        help="EXPLAIN ANALYZE repetitions per query; "
                             "median execution time is reported "
                             "(default 3)")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be >= 1")

    try:
        import psycopg
    except ImportError:
        print("NOT MEASURED: psycopg is not installed, so no Postgres "
              "parity number exists yet.\n"
              'Install it with:  pip install "psycopg[binary]"\n'
              "Then run:  DATABASE_URL=postgresql://user:pass@"
              "localhost:5432/samerows_parity "
              "python3 scripts/postgres_parity.py\n"
              "See docs/WAREHOUSE_PARITY.md.", file=sys.stderr)
        return 2

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        print("NOT MEASURED: DATABASE_URL is not set, so no Postgres "
              "parity number exists yet.\n"
              "Run:  DATABASE_URL=postgresql://user:pass@localhost:"
              "5432/samerows_parity "
              "python3 scripts/postgres_parity.py\n"
              "See docs/WAREHOUSE_PARITY.md.", file=sys.stderr)
        return 2

    try:
        tasks = load_benchmark_tasks()
    except Exception as exc:
        print(f"NOT MEASURED: could not load benchmark query pairs "
              f"({exc}). The pairs live in scripts/benchmark.py, "
              "which needs DuckDB/sqlglot from requirements.txt.",
              file=sys.stderr)
        return 2

    work, work_source = duckdb_work()
    print(f"DuckDB logical work: {work_source}")

    points = []  # (label, logical_work, shared_blocks, exec_ms)
    mismatches = []
    try:
        with psycopg.connect(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '60s'")
                for stmt in SEED_SQL:
                    cur.execute(stmt)
                for name, original, rewrite in tasks:
                    if name not in work:
                        print(f"{name}: skipped (no logical-work value)")
                        continue
                    try:
                        same_rows = (rows_of(cur, original)
                                     == rows_of(cur, rewrite))
                    except Exception as exc:
                        conn.rollback()
                        print(f"{name}: skipped, Postgres rejected a "
                              f"query ({exc}); seed data rolled back, "
                              "rerun after fixing the dialect gap")
                        return 3
                    if not same_rows:
                        mismatches.append(name)
                    for label, sql, logical in (
                            ("original", original, work[name][0]),
                            ("rewrite", rewrite, work[name][1])):
                        blocks_runs, ms_runs = [], []
                        for _ in range(args.runs):
                            blocks, ms = explain(cur, sql)
                            blocks_runs.append(blocks)
                            ms_runs.append(ms)
                        blocks = int(statistics.median(blocks_runs))
                        ms = statistics.median(ms_runs)
                        points.append((f"{name}:{label}", logical,
                                       blocks, ms))
                        print(f"{name} {label}: logical_work={logical} "
                              f"buffer_blocks={blocks} "
                              f"exec_ms_median={ms:.3f}")
            conn.rollback()  # TEMP tables only; leave no trace
    except Exception as exc:
        print(f"NOT MEASURED: Postgres connection/seed failed ({exc}). "
              "No parity number was produced.", file=sys.stderr)
        return 3

    if mismatches:
        print("ROW MISMATCH (rewrite != original on Postgres seed): "
              + ", ".join(mismatches), file=sys.stderr)
    if len(points) < 3:
        print("Too few measured points for a correlation.",
              file=sys.stderr)
        return 1

    rho_blocks = spearman([p[1] for p in points], [p[2] for p in points])
    rho_ms = spearman([p[1] for p in points], [p[3] for p in points])
    print(f"points: {len(points)} queries "
          f"({len(points) // 2} original/rewrite pairs)")
    print(f"Spearman rho, DuckDB logical work vs Postgres "
          f"buffer blocks (shared+local hit+read): {rho_blocks}")
    print(f"Spearman rho, DuckDB logical work vs Postgres "
          f"execution time: {rho_ms}")
    print("Interpretation limits: one small seed scale, warm cache "
          "after the first run, TEMP tables, median of "
          f"{args.runs} runs. A high rho says the metric ranks "
          "queries like Postgres buffer traffic on this workload; "
          "it is not a warehouse cost guarantee. See "
          "docs/WAREHOUSE_PARITY.md.")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
