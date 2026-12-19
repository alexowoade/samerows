"""Layer 3+4 and Layer 2 edge-case tests."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.mechanism import (
    BlueSubmission, RedSubmission, burn_in_multiplier, scaled_red_bounty,
    score_round, settle_provisional,
)
from samerows.red_engine import find_counterexample, parse_ddl
from samerows.sandbox import canonical_hash, evaluate_rewrite, validate_sql
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, DDL, HIDDEN_DATABASES, ORIGINAL_SQL,
)
from samerows.transforms import candidates, rewrite
from samerows.worker import logical_work


# --- Layer 3: cost metric ------------------------------------------------

def test_logical_work_charges_scan_input():
    profile = {"operator": [{
        "type": "RESULT_COLLECTOR", "intermediate_rows": 0, "children": [{
            "type": "TABLE_SCAN", "intermediate_rows": 1,
            "rows_scanned": 100000, "children": []}]}]}
    assert logical_work(profile) == 100000


# --- Layer 3: sandbox ----------------------------------------------------

def test_limit_without_order_rejected_at_any_depth():
    for sql in (
        "SELECT * FROM customers LIMIT 3",
        "SELECT * FROM (SELECT * FROM customers LIMIT 3) s",
        "WITH a AS (SELECT * FROM customers LIMIT 3) SELECT * FROM a",
        "SELECT * FROM customers WHERE id IN "
        "(SELECT customer_id FROM orders LIMIT 2)",
    ):
        ok, reason = validate_sql(sql, ALLOWED_TABLES)
        assert not ok and reason == "limit_without_order_by", sql
    ok, _ = validate_sql(
        "SELECT * FROM (SELECT * FROM customers ORDER BY id LIMIT 3) s",
        ALLOWED_TABLES)
    assert ok


def test_values_literal_cap():
    rows = ", ".join(f"({i})" for i in range(30))
    ok, reason = validate_sql(
        f"SELECT * FROM (VALUES {rows}) v(x)", ALLOWED_TABLES)
    assert not ok and reason == "values_literal_cap_exceeded"


def test_intersect_except_roots_allowed():
    for op in ("INTERSECT", "EXCEPT"):
        ok, _ = validate_sql(
            f"SELECT region FROM customers {op} "
            "SELECT region FROM customers", ALLOWED_TABLES)
        assert ok, op


def test_window_functions_need_deterministic_order():
    ok, reason = validate_sql(
        "SELECT ROW_NUMBER() OVER () AS rn FROM customers", ALLOWED_TABLES)
    assert not ok and "window_without_order_by" in reason
    ok, _ = validate_sql(
        "SELECT ROW_NUMBER() OVER (PARTITION BY region ORDER BY id) AS rn "
        "FROM customers", ALLOWED_TABLES)
    assert ok
    ok, _ = validate_sql(
        "SELECT SUM(amount) OVER (PARTITION BY customer_id) AS s "
        "FROM orders", ALLOWED_TABLES)
    assert ok
    ok, reason = validate_sql(
        "SELECT NTILE(4) OVER (ORDER BY id) AS q FROM customers",
        ALLOWED_TABLES)
    assert not ok


def test_canonical_hash_copycat_variants_collapse():
    base = ("SELECT c.region, SUM(o.amount) AS total FROM customers c "
            "JOIN orders o ON o.customer_id = c.id "
            "WHERE o.status = 'paid' AND c.region <> 'x' "
            "GROUP BY c.region")
    variants = [
        # tautology + swapped equality + reordered AND
        "SELECT c.region, SUM(o.amount) FROM customers c "
        "JOIN orders o ON c.id = o.customer_id "
        "WHERE c.region <> 'x' AND o.status = 'paid' AND 1 = 1 "
        "GROUP BY c.region",
        # trivial subquery wrapper
        f"SELECT * FROM ({base}) wrapped",
        # trivial CTE wrapper
        f"WITH w AS ({base}) SELECT * FROM w",
        # renamed aliases
        "SELECT a.region, SUM(b.amount) AS t FROM customers a "
        "JOIN orders b ON b.customer_id = a.id "
        "WHERE b.status = 'paid' AND a.region <> 'x' GROUP BY a.region",
    ]
    for variant in variants:
        assert canonical_hash(variant) == canonical_hash(base), variant


# --- Layer 4: Blue miner ---------------------------------------------------

def test_blue_miner_solves_hero_query():
    result = rewrite(ORIGINAL_SQL, DDL)
    assert result["transform_applied"]
    assert "correlated_scalar_decorrelation" in result["transforms"]
    ev = evaluate_rewrite(ORIGINAL_SQL, result["rewrite_sql"],
                          HIDDEN_DATABASES, ALLOWED_TABLES)
    assert ev.valid, ev.reason


def test_union_merge_preserves_domain_filter():
    original = (
        "SELECT c.region, 'paid' AS status, SUM(o.amount) AS total "
        "FROM customers c JOIN orders o ON o.customer_id = c.id "
        "WHERE o.status = 'paid' GROUP BY c.region "
        "UNION ALL "
        "SELECT c.region, 'open', SUM(o.amount) "
        "FROM customers c JOIN orders o ON o.customer_id = c.id "
        "WHERE o.status = 'open' GROUP BY c.region")
    result = rewrite(original, DDL)
    assert "union_all_branch_merge" in result["transforms"]
    assert "IN ('paid', 'open')" in result["rewrite_sql"]


def test_not_in_only_with_not_null_proof():
    sql = ("SELECT region FROM customers WHERE id NOT IN "
           "(SELECT customer_id FROM orders)")
    # orders.customer_id and customers.id are NOT NULL in DDL.
    assert "in_to_exists" in rewrite(sql, DDL)["transforms"]
    # Without DDL proof the miner must not touch NOT IN.
    assert not rewrite(sql)["transform_applied"]


def test_candidates_include_each_transform():
    sql = ("SELECT region, COUNT(*) AS n FROM customers "
           "GROUP BY region HAVING region <> 'region_0'")
    names = [c["transforms"] for c in candidates(sql, DDL)]
    assert ["having_to_where_pushdown"] in names


# --- Layer 4: Red engine ---------------------------------------------------

def test_red_engine_parses_ddl():
    schema = parse_ddl(DDL)
    assert schema["customers"]["columns"][0]["pk"]
    assert schema["orders"]["columns"][1]["not_null"]


def test_red_engine_breaks_buggy_rewrite_minimally():
    result = find_counterexample(ORIGINAL_SQL, BUGGY_REWRITE, DDL,
                                 ALLOWED_TABLES)
    assert result is not None and result["verified"]
    total = sum(len(v) for v in result["rows_by_table"].values())
    assert total == 1


def test_red_engine_schema_agnostic():
    ddl = [
        "CREATE TABLE authors (id INTEGER PRIMARY KEY, name VARCHAR)",
        "CREATE TABLE books (id INTEGER PRIMARY KEY, "
        "author_id INTEGER NOT NULL, price DOUBLE)",
    ]
    original = ("SELECT a.name, (SELECT COUNT(*) FROM books b "
                "WHERE b.author_id = a.id) AS n FROM authors a")
    buggy = ("SELECT a.name, COUNT(*) AS n FROM authors a "
             "JOIN books b ON b.author_id = a.id GROUP BY a.name")
    result = find_counterexample(original, buggy, ddl,
                                 {"authors", "books"})
    assert result is not None and result["verified"]


# --- Layer 2 edge cases ----------------------------------------------------

def test_crowded_blue_bounty_scaling_keeps_self_attack_negative():
    for total_blue in (0.5, 1.0, 1.5, 3.0, 10.0):
        reward = 0.3
        bounty = scaled_red_bounty(reward, total_blue)
        # 50/50 split: Red emission share vs Blue slash share, both
        # over the same max(1, S_B) denominator.
        red_emission = 0.5 * bounty
        blue_slash = 0.5 * 0.5 * reward / max(1.0, total_blue)
        assert red_emission < blue_slash, total_blue
    assert scaled_red_bounty(0.3, 1.5) == 0.4 * 0.3 / 1.5


def test_burn_in_ramp_caps_new_coldkey():
    assert burn_in_multiplier(0, 0) == 0.1
    assert burn_in_multiplier(None, None) == 1.0
    assert burn_in_multiplier(10, 5) == 1.0
    assert 0.1 < burn_in_multiplier(5, 5) < 1.0
    # First-epoch max bounty: 0.4 * (1.0 saving * 0.1) = 0.04 pool share.
    assert 0.4 * burn_in_multiplier(0, 0) <= 0.04 + 1e-12


def test_burn_in_applies_in_score_round():
    blues = [BlueSubmission(uid=1, sql=rewrite(ORIGINAL_SQL, DDL)["rewrite_sql"],
                            commit_order=1, coldkey="ck_new",
                            age_epochs=0, clean_rounds=0)]
    result = score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues, [],
                         ALLOWED_TABLES)
    receipt = result.receipts[0]
    assert receipt["burn_in_multiplier"] == 0.1
    assert result.blue_scores[1] < 0.05


def test_settle_provisional_is_mechanism_core():
    weights = settle_provisional([
        {"uid": 1, "quality": 0.3, "digest": "a", "commit_order": 1,
         "coldkey": "ck1"},
        {"uid": 2, "quality": 0.3, "digest": "a", "commit_order": 2,
         "coldkey": "ck2"},
        {"uid": 3, "quality": 0.01, "digest": "b", "commit_order": 3,
         "coldkey": "ck3"},
    ])
    assert weights[1] == 0.3
    assert weights[2] == 0.0  # duplicate digest
    assert weights[3] == 0.0  # below saving floor
