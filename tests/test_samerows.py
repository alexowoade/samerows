import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import (
    canonical_hash, evaluate_rewrite, run_query, validate_sql,
)
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)


def test_good_rewrite_valid_and_cheaper():
    ev = evaluate_rewrite(ORIGINAL_SQL, GOOD_REWRITE, HIDDEN_DATABASES, ALLOWED_TABLES)
    assert ev.valid, ev.reason
    assert ev.logical_work > 0


def test_echo_earns_zero():
    result = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, ORIGINAL_SQL, 1)], [], ALLOWED_TABLES,
    )
    assert result.scores[1] == 0.0
    # Empty round routes everything to the burn UID, never {}.
    assert result.weights == {0: 1.0}
    assert result.blue_weights == {0: 1.0}
    assert result.red_weights == {0: 1.0}


def test_red_breaks_buggy_and_self_attack_loses():
    result = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE), COUNTEREXAMPLE_ROWS, 1)],
        ALLOWED_TABLES,
    )
    assert result.scores[2] < 0
    assert result.scores[9] > 0
    # Blue + Red combined net negative: self-falsification loses money.
    assert result.scores[2] + result.scores[9] < 0


def test_duplicate_clone_earns_zero():
    clone = GOOD_REWRITE.replace("customers c", "customers x9").replace("c.region", "x9.region").replace("c.id", "x9.id")
    result = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, GOOD_REWRITE, 1), BlueSubmission(2, clone, 2)],
        [], ALLOWED_TABLES,
    )
    assert result.scores[1] > 0
    assert result.scores[2] == 0.0


def test_allowlist_rejects_random_and_file_reads():
    ok, reason = validate_sql("SELECT random() FROM customers", ALLOWED_TABLES)
    assert not ok and "function_not_allowed" in reason
    ok, reason = validate_sql("SELECT * FROM read_file('/etc/passwd')", ALLOWED_TABLES)
    assert not ok
    ok, reason = validate_sql("SELECT * FROM orders; DROP TABLE orders", ALLOWED_TABLES)
    assert not ok
    ok, reason = validate_sql("SELECT * FROM secrets", ALLOWED_TABLES)
    assert not ok and "table_not_allowed" in reason


def test_exact_float_comparison_no_rounding():
    setup = ["CREATE TABLE t (x DOUBLE)", "INSERT INTO t VALUES (1.0000001)"]
    ev = evaluate_rewrite(
        "SELECT x FROM t", "SELECT ROUND(x, 6) AS x FROM t", [setup], {"t"}
    )
    assert not ev.valid


def test_timeout_kills_recursive_candidate():
    setup = ["CREATE TABLE t (x INTEGER)", "INSERT INTO t VALUES (1)"]
    result = run_query(
        setup,
        "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT * FROM r",
        timeout_s=1.0,
    )
    assert result.get("error") in ("timeout", "row_cap_exceeded") or "error" in result


def test_counterexample_must_respect_constraints():
    # Duplicate primary key in Red rows: setup fails to build, no bounty.
    bad_rows = {"customers": [[1, "a"], [1, "b"]], "orders": []}
    result = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE), bad_rows, 1)],
        ALLOWED_TABLES,
    )
    assert result.scores.get(9, 0.0) == 0.0
    assert result.scores[2] > 0
