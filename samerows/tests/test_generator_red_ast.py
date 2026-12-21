"""Schema-agnostic histogram generator + AST-guided Red.

Generator databases are proven by executing them in the sandbox
worker (DuckDB enforces PK/FK/NOT NULL/CHECK on insert), never by
inspecting the generated SQL text alone.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.generator import generate_databases
from samerows.red_engine import candidate_databases, find_counterexample, parse_ddl
from samerows.sandbox import check_counterexample, run_query
from samerows.tasks import DDL

SCHEMA_A = [  # FK + CHECK range + CHECK IN + nullable
    "CREATE TABLE authors (id INTEGER PRIMARY KEY, "
    "name VARCHAR NOT NULL, "
    "rating DOUBLE CHECK (rating >= 0 AND rating <= 5))",
    "CREATE TABLE books (id INTEGER PRIMARY KEY, "
    "author_id INTEGER NOT NULL REFERENCES authors(id), "
    "title VARCHAR, price DOUBLE CHECK (price > 0), "
    "status VARCHAR CHECK (status IN ('draft', 'live')))",
]
SCHEMA_B = [  # table-level PK/UNIQUE/FK, date/bool/decimal
    "CREATE TABLE warehouses (code VARCHAR, city VARCHAR NOT NULL, "
    "PRIMARY KEY (code))",
    "CREATE TABLE shipments (id INTEGER, warehouse_code VARCHAR, "
    "shipped_on DATE, express BOOLEAN, weight DECIMAL(10,2) "
    "CHECK (weight >= 1), tracking VARCHAR, "
    "PRIMARY KEY (id), UNIQUE (tracking), "
    "FOREIGN KEY (warehouse_code) REFERENCES warehouses(code))",
]
SCHEMA_C = [  # standalone + self-reference + composite PK
    "CREATE TABLE employees (id INTEGER PRIMARY KEY, "
    "manager_id INTEGER REFERENCES employees(id), "
    "level INTEGER CHECK (level BETWEEN 1 AND 10), "
    "email VARCHAR UNIQUE)",
    "CREATE TABLE tags (label VARCHAR, kind VARCHAR, "
    "PRIMARY KEY (label, kind))",
]
SCHEMAS = [SCHEMA_A, SCHEMA_B, SCHEMA_C]


def _scalar(setup, sql):
    result = run_query(setup, sql)
    assert "error" not in result, result
    tag, value = result["rows"][0][0]
    # Worker encodes floats/decimals as strings to stay exact.
    if tag in ("float", "decimal"):
        return float(value)
    return value


def test_generator_legacy_demo_backwards_compatible():
    # No ddl, and demo ddl without histograms: byte-identical legacy.
    assert generate_databases(42) == generate_databases(42, ddl=DDL)
    databases = generate_databases(7, count=3)
    assert not any("INSERT" in s for s in databases[0])
    assert any("region_x" in s for s in databases[1])


@pytest.mark.parametrize("ddl", SCHEMAS)
def test_generator_three_schemas_deterministic_and_valid(ddl):
    first = generate_databases(11, count=3, ddl=ddl)
    assert first == generate_databases(11, count=3, ddl=ddl)
    assert first != generate_databases(12, count=3, ddl=ddl)
    assert len(first) == 3
    assert not any("INSERT" in s for s in first[0])  # empty DB
    schema = parse_ddl(ddl)
    for setup in first:
        for table in schema:
            # Executing the setup proves PK/FK/NOT NULL/CHECK hold;
            # a violation surfaces as a worker error here.
            count = _scalar(setup, f'SELECT COUNT(*) FROM "{table}"')
            assert count >= 0
    # Skewed DB actually populated, edge DB small.
    for table in schema:
        assert _scalar(first[1], f'SELECT COUNT(*) FROM "{table}"') == 3
        assert _scalar(first[2], f'SELECT COUNT(*) FROM "{table}"') >= 20


def test_generator_fk_and_pk_respected():
    setup = generate_databases(3, count=3, ddl=SCHEMA_A)[2]
    orphans = _scalar(
        setup,
        "SELECT COUNT(*) FROM books b LEFT JOIN authors a "
        "ON b.author_id = a.id WHERE a.id IS NULL")
    assert orphans == 0
    dupes = _scalar(
        setup,
        "SELECT COUNT(*) FROM (SELECT id FROM books "
        "GROUP BY id HAVING COUNT(*) > 1)")
    assert dupes == 0
    # Self-reference and composite PK schema also inserts cleanly.
    setup_c = generate_databases(3, count=3, ddl=SCHEMA_C)[2]
    assert _scalar(
        setup_c,
        "SELECT COUNT(*) FROM employees e "
        "LEFT JOIN employees m ON e.manager_id = m.id "
        "WHERE e.manager_id IS NOT NULL AND m.id IS NULL") == 0


def test_generator_check_respected():
    setup = generate_databases(5, count=3, ddl=SCHEMA_A)[2]
    assert _scalar(setup, "SELECT MIN(price) FROM books") > 0
    assert _scalar(
        setup,
        "SELECT COUNT(*) FROM books "
        "WHERE status NOT IN ('draft', 'live')") == 0
    assert _scalar(setup, "SELECT MAX(rating) FROM authors") <= 5
    setup_b = generate_databases(5, count=3, ddl=SCHEMA_B)[2]
    assert _scalar(setup_b, "SELECT MIN(weight) FROM shipments") >= 1


def test_generator_histogram_null_and_distinct_effects():
    base = {"books": {"title": {"null_fraction": 0.0},
                      "status": {"distinct_count": 2}}}
    nulled = {"books": {"title": {"null_fraction": 0.6},
                        "status": {"distinct_count": 2}}}
    setup_base = generate_databases(9, 3, ddl=SCHEMA_A,
                                    histograms=base)[2]
    setup_null = generate_databases(9, 3, ddl=SCHEMA_A,
                                    histograms=nulled)[2]
    nulls_base = _scalar(
        setup_base,
        "SELECT COUNT(*) FROM books WHERE title IS NULL")
    total, nulls = run_query(
        setup_null,
        "SELECT COUNT(*), SUM(CASE WHEN title IS NULL THEN 1 "
        "ELSE 0 END) FROM books")["rows"][0]
    assert nulls_base == 0
    assert nulls[1] / total[1] > 0.35  # 0.6 target, seeded sample

    # distinct_count on a free string column: 2 vs 40 pool members.
    ddl = ["CREATE TABLE events (id INTEGER PRIMARY KEY, "
           "kind VARCHAR, amount DOUBLE)"]
    few = generate_databases(
        9, 3, ddl=ddl,
        histograms={"events": {"kind": {"distinct_count": 2}}})[2]
    many = generate_databases(
        9, 3, ddl=ddl,
        histograms={"events": {"kind": {"distinct_count": 40}}})[2]
    assert _scalar(few, "SELECT COUNT(DISTINCT kind) FROM events") <= 2
    assert _scalar(many, "SELECT COUNT(DISTINCT kind) FROM events") > 10


def test_generator_histogram_buckets_and_minmax_forms():
    ddl = ["CREATE TABLE events (id INTEGER PRIMARY KEY, "
           "amount DOUBLE, qty INTEGER)"]
    # {lo,hi,count} buckets pin amount; [lo,hi,count] list buckets
    # and {min,max} pin qty.
    histograms = {"events": {
        "amount": {"buckets": [{"lo": 900, "hi": 1000, "count": 10}]},
        "qty": {"min": 7, "max": 9,
                "buckets": [[7, 9, 5]]},
    }}
    setup = generate_databases(4, 3, ddl=ddl,
                               histograms=histograms)[2]
    assert _scalar(setup, "SELECT MIN(amount) FROM events") >= 900
    assert _scalar(setup, "SELECT MAX(amount) FROM events") <= 1000
    assert _scalar(setup, "SELECT MIN(qty) FROM events") >= 7
    assert _scalar(setup, "SELECT MAX(qty) FROM events") <= 9
    # {min,max,count} bucket dicts and list-form histograms work too.
    list_form = [{"table": "events", "column": "amount",
                  "buckets": [{"min": 0, "max": 10, "count": 3}]}]
    setup2 = generate_databases(4, 3, ddl=ddl,
                                histograms=list_form)[2]
    assert _scalar(setup2, "SELECT MAX(amount) FROM events") <= 10


def test_generator_rejects_row_shaped_histograms():
    with pytest.raises(ValueError, match="row-data"):
        generate_databases(1, 3, ddl=SCHEMA_A,
                           histograms={"books": {"rows": [[1, "x"]]}})
    with pytest.raises(ValueError, match="row-data"):
        generate_databases(
            1, 3, ddl=SCHEMA_A,
            histograms={"books": {"title": {"samples": ["x"]}}})


# --- AST-guided Red -----------------------------------------------------

ORDERS_DDL = [
    "CREATE TABLE customers (id INTEGER PRIMARY KEY, region VARCHAR)",
    "CREATE TABLE orders (id INTEGER PRIMARY KEY, "
    "customer_id INTEGER, amount DOUBLE, status VARCHAR)",
]
ALLOWED = {"customers", "orders"}


def _assert_break(original, target, ddl=ORDERS_DDL, allowed=ALLOWED):
    result = find_counterexample(original, target, ddl, allowed)
    assert result is not None and result["verified"], result
    ok, _ = check_counterexample(original, target, ddl, allowed,
                                 rows_by_table=result["rows_by_table"])
    assert ok
    return result


def test_red_breaks_status_refunded_filter_bug():
    # Generic boundary values (void/__unseen__/'') never include
    # 'refunded' or 'paid'; only literal mining can break this.
    result = _assert_break(
        "SELECT id, amount FROM orders WHERE status = 'refunded'",
        "SELECT id, amount FROM orders WHERE status = 'paid'")
    statuses = [row[3] for row in result["rows_by_table"]["orders"]]
    assert "refunded" in statuses or "paid" in statuses


def test_red_breaks_amount_range_boundary_bug():
    result = _assert_break(
        "SELECT id FROM orders WHERE amount > 500 AND amount < 505",
        "SELECT id FROM orders WHERE amount >= 500 AND amount < 505")
    amounts = [row[2] for row in result["rows_by_table"]["orders"]]
    assert 500.0 in amounts


def test_red_breaks_having_count_threshold_bug():
    result = _assert_break(
        "SELECT status, COUNT(*) AS n FROM orders "
        "GROUP BY status HAVING COUNT(*) = 4",
        "SELECT status, COUNT(*) AS n FROM orders "
        "GROUP BY status HAVING COUNT(*) >= 4")
    assert result["pattern"].startswith("having_threshold:")
    assert len(result["rows_by_table"]["orders"]) >= 5


def test_red_ast_diff_classes_prioritized():
    schema = parse_ddl(ORDERS_DDL)
    original = ("SELECT c.region, COUNT(o.id) AS n FROM customers c "
                "LEFT JOIN orders o ON o.customer_id = c.id "
                "GROUP BY c.region")
    target = ("SELECT c.region, COUNT(o.id) AS n FROM customers c "
              "JOIN orders o ON o.customer_id = c.id "
              "GROUP BY c.region")
    candidates = candidate_databases(schema, original, target)
    assert candidates[0][0].startswith("ast_diff:left_join_to_inner")
    result = _assert_break(original, target)
    assert result["pattern"].startswith("ast_diff:left_join_to_inner")

    distinct_candidates = candidate_databases(
        schema,
        "SELECT DISTINCT region FROM customers",
        "SELECT region FROM customers")
    assert distinct_candidates[0][0].startswith(
        "ast_diff:dropped_distinct")

    missing_candidates = candidate_databases(
        schema,
        "SELECT id FROM orders WHERE status = 'paid'",
        "SELECT id FROM orders")
    assert missing_candidates[0][0].startswith(
        "ast_diff:missing_where_predicate")

    # Miner signature: no SQL still returns the generic classes.
    generic = candidate_databases(schema)
    assert generic[0][0] == "orphan_parent_empty_child"


def test_red_breaks_not_in_nullable_bug():
    result = _assert_break(
        "SELECT id FROM customers WHERE id NOT IN "
        "(SELECT customer_id FROM orders)",
        "SELECT id FROM customers WHERE id NOT IN "
        "(SELECT customer_id FROM orders "
        "WHERE customer_id IS NOT NULL)")
    assert result["pattern"].startswith("ast_diff:not_in_nullable")
    assert any(row[1] is None
               for row in result["rows_by_table"]["orders"])


# --- PR action histogram weighting --------------------------------------

def test_pr_check_histograms_weight_work():
    path = (Path(__file__).resolve().parents[1] / "integrations"
            / "github_action" / "samerows_pr_check.py")
    spec = importlib.util.spec_from_file_location(
        "samerows_pr_check_weighted", path)
    pr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pr)
    from samerows.tasks import ORIGINAL_SQL

    ddl, allowed = pr.load_schema(";\n".join(DDL) + ";")
    plain = pr.check_sql(ORIGINAL_SQL, ddl, allowed)
    histograms = {
        "customers": {"id": {"row_count": 60, "distinct_count": 60},
                      "region": {"distinct_count": 5}},
        "orders": {"id": {"row_count": 800},
                   "customer_id": {"distinct_count": 60,
                                   "min": 1, "max": 60},
                   "amount": {"min": 0, "max": 500,
                              "buckets": [{"lo": 0, "hi": 100,
                                           "count": 900},
                                          {"lo": 100, "hi": 500,
                                           "count": 100}]},
                   "status": {"distinct_count": 3}},
    }
    weighted = pr.check_sql(ORIGINAL_SQL, ddl, allowed,
                            histograms=histograms)
    assert plain["histograms_weighted"] is False
    assert weighted["histograms_weighted"] is True
    assert weighted["verified"]
    # Weighted databases are far larger than the edge micro-databases,
    # so measured work must move, not just be relabelled.
    assert weighted["work_before"] != plain["work_before"]
    assert weighted["work_after"] < weighted["work_before"]
