import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (
    MIN_SAVING_FLOOR, BlueSubmission, RedSubmission, score_round,
)
from samerows.round_state import NON_REVEAL_PENALTY, Phase, RoundStateMachine
from samerows.sandbox import canonical_hash, commit_hash, evaluate_rewrite
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)
from samerows.transforms import rewrite
from samerows.worker import encode


def _round(blues, reds, **kw):
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
                       blues, reds, ALLOWED_TABLES, **kw)


def test_red_injection_table_key_rejected():
    evil = {"customers; DROP TABLE orders": [[1, "x"]]}
    result = _round(
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE), evil, 1)])
    assert result.red_scores[9] == 0.0
    assert result.blue_scores[2] > 0
    assert "table_not_allowed" in result.receipts[-1]["reason"]


def test_red_string_value_cannot_inject():
    rows = {"customers": [[1, "x'); DROP TABLE orders; --"]], "orders": []}
    result = _round(
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE), rows, 1)])
    # Stored as a plain string value; the break still verifies safely.
    assert result.red_scores[9] > 0


def test_red_wrong_column_count_and_non_finite_rejected():
    for rows in ({"customers": [[1]], "orders": []},
                 {"customers": [[1, "x", "extra"]], "orders": []},
                 {"customers": [[1, float("nan")]], "orders": []},
                 {"orders": [[1, 1, float("inf"), "paid"]]}):
        result = _round(
            [BlueSubmission(2, BUGGY_REWRITE, 1)],
            [RedSubmission(9, canonical_hash(BUGGY_REWRITE), rows, 1)])
        assert result.red_scores[9] == 0.0, rows
        assert result.blue_scores[2] > 0, rows


def test_schema_equality_empty_result():
    setup = ["CREATE TABLE t (x INTEGER, y VARCHAR)"]
    ev = evaluate_rewrite(
        "SELECT x, y FROM t", "SELECT y, x FROM t", [setup], {"t"})
    assert not ev.valid and "schema_mismatch" in ev.reason
    ev = evaluate_rewrite(
        "SELECT x FROM t", "SELECT CAST(x AS DOUBLE) AS x FROM t",
        [setup], {"t"})
    assert not ev.valid and "schema_mismatch" in ev.reason


def test_negative_zero_canonicalized():
    assert encode(-0.0) == encode(0.0)
    assert encode(float("nan")) == ["float", "nan"]


def test_distinct_removal_only_when_projection_unique_per_group():
    safe = rewrite(
        "SELECT DISTINCT region, COUNT(*) AS n FROM customers GROUP BY region")
    assert "DISTINCT" not in safe["rewrite_sql"].upper()
    unsafe = rewrite(
        "SELECT DISTINCT region FROM customers GROUP BY region, id")
    assert "DISTINCT" in unsafe["rewrite_sql"].upper()


def test_same_uid_blue_and_red_scores_not_overwritten():
    result = _round(
        [BlueSubmission(5, BUGGY_REWRITE, 1)],
        [RedSubmission(5, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1)])
    assert result.blue_scores[5] < 0
    assert result.red_scores[5] > 0
    assert result.scores[5] == result.blue_scores[5] + result.red_scores[5]
    assert result.scores[5] < 0


def test_lone_red_break_does_not_capture_whole_pool():
    # Established Blue: holdback bond funded, so bounty is payable
    # from collected slash (fresh Blue would escrow it, paying 0).
    ledger = RewardDebtLedger(holdback={"uid:2": 0.5})
    result = _round(
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1)],
        ledger=ledger)
    # Bounty share stays proportional; burn UID takes the remainder.
    assert 0 < result.red_weights[9] < 0.25
    assert result.red_weights[0] > 0.75
    assert abs(sum(result.red_weights.values()) - 1.0) < 1e-9
    # Emission terms at the current 50/50 split: Red capture is smaller
    # than the Blue slash, so self-falsification loses actual emission.
    red_emission = 0.5 * result.red_weights[9]
    assert red_emission < abs(result.blue_scores[2])
    # Empty Red round burns everything instead of crashing / {}.
    empty = _round([BlueSubmission(1, GOOD_REWRITE, 1)], [])
    assert empty.red_weights == {0: 1.0}
    assert empty.blue_weights[1] < 1.0 and empty.blue_weights[0] > 0


def test_min_saving_floor_and_standing_best_ratchet():
    # Per-task standing best carries SQL, rerun on this round's
    # databases: replaying the standing rewrite earns zero against
    # its own rerun work.
    first = _round([BlueSubmission(1, GOOD_REWRITE, 1)], [])
    assert first.blue_scores[1] >= MIN_SAVING_FLOOR
    best = first.new_standing_best
    assert best and best["work"] > 0 and best["sql"] == GOOD_REWRITE
    second = _round([BlueSubmission(1, GOOD_REWRITE, 1)], [],
                    standing_best=best, task_id=best["task_id"])
    assert second.blue_scores[1] == 0.0
    assert second.standing_best_rerun_work == best["work"]
    assert second.new_standing_best_work == best["work"]
    # A bare legacy work number is never a baseline across databases.
    legacy = _round([BlueSubmission(1, GOOD_REWRITE, 1)], [],
                    standing_best_work=1)
    assert legacy.blue_scores[1] > 0
    # A broken rewrite never lowers the standing best.
    broken = _round(
        [BlueSubmission(2, BUGGY_REWRITE, 1)],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1)],
        standing_best=best, task_id=best["task_id"])
    assert broken.new_standing_best_work == best["work"]


def test_coldkey_cap_and_coldkey_keyed_debt():
    # Two hotkeys, one coldkey: only the first earns.
    clone = GOOD_REWRITE.replace("customers c", "customers x9") \
        .replace("c.region", "x9.region").replace("c.id", "x9.id")
    result = _round(
        [BlueSubmission(1, GOOD_REWRITE, 1, coldkey="ckA"),
         BlueSubmission(2, clone, 2, coldkey="ckA")], [])
    assert result.blue_scores[1] > 0
    # Debt follows the coldkey across hotkey rotation.
    ledger = RewardDebtLedger()
    _round([BlueSubmission(2, BUGGY_REWRITE, 1, coldkey="ckB")],
           [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                          COUNTEREXAMPLE_ROWS, 1, coldkey="ckC")],
           ledger=ledger)
    assert ledger.debt.get("ck:ckB", 0) > 0
    result = _round([BlueSubmission(7, GOOD_REWRITE, 1, coldkey="ckB")],
                    [], ledger=ledger)
    assert result.adjusted_scores[7] < result.scores[7]


def test_ledger_persistence_round_trip(tmp_path):
    ledger = RewardDebtLedger()
    ledger.apply({"ck:abc": -0.2, "uid:3": 0.1})
    path = tmp_path / "ledger.json"
    ledger.save(path)
    loaded = RewardDebtLedger.load(path)
    assert loaded.debt == {"ck:abc": 0.2}
    assert len(loaded.audit) == 2
    assert RewardDebtLedger.load(tmp_path / "missing.json").debt == {}


def test_commit_reveal_state_machine():
    sm = RoundStateMachine()
    assert sm.phase is Phase.TASK_PUBLISHED
    sm.advance()  # BLUE_COMMIT
    order = sm.commit("blue", 1, commit_hash(1, "salt", "SELECT 1"))
    sm.commit("blue", 2, commit_hash(2, "salt", "SELECT 2"))
    assert order == 1
    sm.advance()  # BLUE_REVEAL
    assert sm.reveal("blue", 1, "salt", "SELECT 1") is True
    assert sm.reveal("blue", 2, "salt", "SELECT 999") is False  # mismatch
    sm.advance(); sm.advance(); sm.advance()  # RED_COMMIT, RED_REVEAL, SETTLED
    assert sm.phase is Phase.SETTLED
    assert sm.settle_penalties() == {2: -NON_REVEAL_PENALTY}
    assert sm.revealed("blue") == [(1, "SELECT 1", 1)]
