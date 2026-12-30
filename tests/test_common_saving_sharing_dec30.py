"""Quench peer audit, 30 Dec 2026: padded-copy Sybil farm.

The old 2% near-equal-work band had a cliff. A copy of GOOD padded
with one extra small scan (work 16000 -> 16370 on DuckDB 2.0.1,
+2.31%) escaped the band and earned in full under a second
coldkey: scores 0.4015 solo, 0.7892 for two wallets, 1.1645 for
three, filling the Blue pool. Common-saving sharing pays the
task saving once: unbroken survivors split at most the best
provisional saving, proportional to their own provisional.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, score_round
from samerows.tasks import (
    ALLOWED_TABLES, DDL, GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)


def _pad(n):
    # One extra small scan: same rows, distinct canonical hash,
    # logical work above the old 2% band for n=168 (+2.31% on
    # DuckDB 2.0.1; work numbers differ by pin, the sharing cap
    # does not depend on them).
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


def _round(sqls, clean_rounds=5):
    blues = [BlueSubmission(i + 1, sql, i + 1, coldkey=f"ck{i}",
                            clean_rounds=clean_rounds)
             for i, sql in enumerate(sqls)]
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues, [],
                       ALLOWED_TABLES, ledger=RewardDebtLedger())


def test_padded_copies_cannot_multiply_blue_reward():
    solo = _round([GOOD_REWRITE])
    solo_score = solo.blue_scores[1]
    assert solo_score > 0
    for sqls in ([GOOD_REWRITE, _pad(168)],
                 [GOOD_REWRITE, _pad(168), _pad(500)]):
        r = _round(sqls)
        total = sum(r.blue_scores.values())
        # Paid once for the common saving, however many wallets.
        assert total == pytest.approx(solo_score, rel=1e-9)
        # Every survivor still earns a share; best keeps the most.
        assert all(v > 0 for v in r.blue_scores.values())
        assert r.blue_scores[1] == max(r.blue_scores.values())
        shares = [x["common_saving_share"] for x in r.receipts
                  if x.get("role") == "blue"
                  and "common_saving_share" in x]
        assert len(shares) == len(sqls)
        assert all(0 < s < 1 for s in shares)


def test_distinct_honest_rewrite_still_earns_share():
    solo_best = _round([GOOD_REWRITE]).blue_scores[1]
    solo_distinct = _round([DISTINCT_REWRITE]).blue_scores[1]
    assert 0 < solo_distinct < solo_best
    r = _round([GOOD_REWRITE, DISTINCT_REWRITE])
    # One common saving, split by provisional: distinct rewrite is
    # not zeroed, best keeps the largest share, total is capped.
    assert sum(r.blue_scores.values()) == pytest.approx(
        solo_best, rel=1e-9)
    assert 0 < r.blue_scores[2] < r.blue_scores[1]
    ratio = r.blue_scores[2] / r.blue_scores[1]
    assert ratio == pytest.approx(solo_distinct / solo_best, rel=1e-9)


def test_fresh_burn_in_copies_share_capped_saving():
    # Burn-in slows a fresh farm (multiplier 0.1 at clean_rounds=0)
    # but aged copies were the hole; fresh copies must also split
    # one capped saving, not each earn their capped saving in full.
    solo_fresh = _round([GOOD_REWRITE], clean_rounds=0).blue_scores[1]
    r = _round([GOOD_REWRITE, _pad(168), _pad(500)], clean_rounds=0)
    assert sum(r.blue_scores.values()) == pytest.approx(
        solo_fresh, rel=1e-9)
