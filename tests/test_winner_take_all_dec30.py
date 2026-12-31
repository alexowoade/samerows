"""Crowding-out fix, 30 Dec 2026: winner-take-all Blue payout.

Proportional common-saving sharing (9b47ee0) capped the total paid
for one task saving, but left dilution: N work-padded copies under
N coldkeys took most of the capped saving, so the honest best
rewrite could be crowded toward zero without any copy beating it.
Winner-take-all pays only the best unbroken rewrite (lowest logical
work, earliest commit on a tie). Copies earn only by beating the
best work. Stated tradeoff: the second honest rewrite earns 0.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (
    BlueSubmission, RedSubmission, mechanism_config, score_round,
    settle_provisional,
)
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_STATUS_REWRITE, DDL, GOOD_REWRITE,
    HIDDEN_DATABASES, ORIGINAL_SQL,
)


def _pad(n):
    # One extra small scan: same rows, distinct canonical hash,
    # logical work above GOOD (padding levels from the peer audit).
    return GOOD_REWRITE.replace(
        ") a ON a.customer_id = c.id",
        f") a ON a.customer_id = c.id CROSS JOIN "
        f"(SELECT COUNT(*) AS pad FROM orders WHERE id < {n}) p")


# Genuinely distinct honest rewrite: direct join + group, no
# pre-aggregation subquery. Worse work than GOOD, still saving.
DISTINCT_REWRITE = """
SELECT c.region,
       SUM(CASE WHEN o.status = 'paid' THEN o.amount END) AS paid_total,
       COUNT(o.id) AS order_count
FROM customers c
LEFT JOIN orders o ON o.customer_id = c.id
GROUP BY c.id, c.region
"""


def _round(sqls, clean_rounds=5, reds=()):
    if isinstance(clean_rounds, int):
        clean_rounds = [clean_rounds] * len(sqls)
    blues = [BlueSubmission(i + 1, sql, i + 1, coldkey=f"ck{i}",
                            clean_rounds=clean_rounds[i])
             for i, sql in enumerate(sqls)]
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues,
                       list(reds), ALLOWED_TABLES,
                       ledger=RewardDebtLedger())


def test_padded_copies_cannot_crowd_out_best_rewrite():
    solo = _round([GOOD_REWRITE])
    solo_score = solo.blue_scores[1]
    assert solo_score > 0
    for sqls in ([GOOD_REWRITE, _pad(168)],
                 [GOOD_REWRITE, _pad(168), _pad(500)],
                 [GOOD_REWRITE] + [_pad(n) for n in
                                   (50, 168, 300, 500, 900)]):
        r = _round(sqls)
        # Best rewrite keeps its full solo score: no dilution,
        # however many coldkeys crowd the round.
        assert r.blue_scores[1] == pytest.approx(solo_score, rel=1e-9)
        assert r.blue_weights[1] == pytest.approx(
            solo.blue_weights[1], rel=1e-9)
        # Every copy earns exactly zero; total is paid once.
        assert all(r.blue_scores[uid] == 0.0
                   for uid in range(2, len(sqls) + 1))
        assert sum(r.blue_scores.values()) == pytest.approx(
            solo_score, rel=1e-9)
        labels = {x["uid"]: x["winner_take_all"]
                  for x in r.receipts if x.get("role") == "blue"
                  and "winner_take_all" in x}
        assert labels[1] == "best_unbroken_rewrite"
        assert all(v == "not_best_unbroken_rewrite"
                   for uid, v in labels.items() if uid != 1)


def test_second_honest_rewrite_earns_zero_tradeoff():
    # The stated cost of winner-take-all: a distinct honest rewrite
    # that does not beat the best work earns 0 that round, instead
    # of a proportional share. Solo it would have earned > 0.
    solo_best = _round([GOOD_REWRITE]).blue_scores[1]
    solo_distinct = _round([DISTINCT_REWRITE]).blue_scores[1]
    assert 0 < solo_distinct < solo_best
    r = _round([GOOD_REWRITE, DISTINCT_REWRITE])
    assert r.blue_scores[1] == pytest.approx(solo_best, rel=1e-9)
    assert r.blue_scores[2] == 0.0


def test_fresh_best_beats_aged_padded_copy():
    # Winner is picked by logical work, not provisional: an aged
    # padded copy (full burn-in multiplier, provisional near the
    # solo score) cannot outrank a fresh honest best rewrite
    # (multiplier 0.1). The fresh winner keeps its burn-in-scaled
    # solo score; the aged copy earns zero.
    solo_fresh = _round([GOOD_REWRITE], clean_rounds=0).blue_scores[1]
    r = _round([GOOD_REWRITE, _pad(168)], clean_rounds=[0, 5])
    assert r.blue_scores[1] == pytest.approx(solo_fresh, rel=1e-9)
    assert r.blue_scores[2] == 0.0


def test_broken_best_does_not_block_survivor():
    # Winner selection runs after Red breaks: a broken rewrite
    # cannot win, and the surviving honest rewrite keeps its solo
    # score (peer audit issue #1, finding 1, still held).
    solo = _round([GOOD_REWRITE])
    rows = {"customers": [[1, "x"]], "orders": [[0, 1, 0, "x"]]}
    r = _round(
        [GOOD_REWRITE, BUGGY_STATUS_REWRITE],
        reds=[RedSubmission(3, canonical_hash(BUGGY_STATUS_REWRITE),
                            rows, 2, coldkey="ck_red")])
    assert r.blue_scores[1] == pytest.approx(solo.blue_scores[1],
                                             rel=1e-9)
    assert r.blue_scores[2] < 0  # broken: slashed, not zeroed winner


def test_settle_provisional_winner_take_all_tie_earliest():
    weights = settle_provisional([
        {"uid": 1, "quality": 0.3, "digest": "a", "commit_order": 2,
         "coldkey": "ck1"},
        {"uid": 2, "quality": 0.3, "digest": "b", "commit_order": 1,
         "coldkey": "ck2"},
        {"uid": 3, "quality": 0.29, "digest": "c", "commit_order": 3,
         "coldkey": "ck3"},
    ])
    # Equal best quality: earliest commit wins all, rest zero.
    assert weights[2] == pytest.approx(0.3)
    assert weights[1] == 0.0
    assert weights[3] == 0.0


def test_config_records_winner_take_all():
    # Scoring changed, so the receipt config must say so (and the
    # config hash therefore changes with it).
    assert mechanism_config()["blue_payout"] == \
        "winner_take_all_best_unbroken"
