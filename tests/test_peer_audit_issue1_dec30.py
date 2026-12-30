"""Peer audit issue #1 (ClearNet, 30 Dec 2026): two scoring edges.

1. Near-equal clustering ran before Red breaks, so a broken
   near-equal neighbour halved a surviving honest Blue's reward
   (and its own slash / the Red nominal bounty).
2. Escrowed bounty release credited a reassigned UID when the
   original Red submitted nothing that round, and silently
   destroyed the escrow when the new owner did submit.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, BUGGY_STATUS_REWRITE,
    COUNTEREXAMPLE_ROWS, DDL, GOOD_REWRITE, HIDDEN_DATABASES,
    ORIGINAL_SQL,
)

ROWS = {"customers": [[1, "x"]], "orders": [[0, 1, 0, "x"]]}


def _round(blues, reds, **kw):
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
                       blues, reds, ALLOWED_TABLES, **kw)


def test_broken_near_equal_neighbour_does_not_dilute_survivor():
    solo = _round(
        [BlueSubmission(1, GOOD_REWRITE, 1, coldkey="ck_good",
                        clean_rounds=5)],
        [], ledger=RewardDebtLedger())
    r = _round(
        [BlueSubmission(1, GOOD_REWRITE, 1, coldkey="ck_good",
                        clean_rounds=5),
         BlueSubmission(2, BUGGY_STATUS_REWRITE, 2,
                        coldkey="ck_fresh")],
        [RedSubmission(3, canonical_hash(BUGGY_STATUS_REWRITE),
                       ROWS, 2, coldkey="ck_red_fresh")],
        ledger=RewardDebtLedger())
    # Survivor keeps its solo provisional/weight.
    assert r.blue_scores[1] == pytest.approx(solo.blue_scores[1])
    assert r.blue_weights[1] == pytest.approx(solo.blue_weights[1])
    # Broken Blue slashed on pre-cluster provisional, Red nominal
    # bounty on the same stake (fresh bond: payable 0, escrowed).
    # Nominal bounty keeps the pre-existing crowded-Blue scaling
    # 1/max(1, total Blue provisional): both Blues have provisional
    # solo.blue_scores[1], so on DuckDB 1.4.1 total is ~1.03 and
    # the bounty is 0.4*solo/1.03 = 0.2, not 0.4*solo. On 2.0.1
    # total is <1 and the scale is 1.
    assert r.blue_scores[2] == pytest.approx(-0.5 * solo.blue_scores[1])
    assert r.red_scores[3] == pytest.approx(
        0.4 * solo.blue_scores[1]
        / max(1.0, 2 * solo.blue_scores[1]))
    assert r.bounty_payable[3] == 0.0
    assert r.bounty_escrowed[3] == pytest.approx(r.red_scores[3])


def _escrow_ledger():
    ledger = RewardDebtLedger()
    _round([BlueSubmission(10, BUGGY_REWRITE, 1, coldkey="ck_target")],
           [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                          COUNTEREXAMPLE_ROWS, 1,
                          coldkey="ck_old_red")],
           ledger=ledger)
    assert len(ledger.pending_bounties) == 1
    return ledger


def _repay_round(ledger, **kw):
    return _round(
        [BlueSubmission(10, GOOD_REWRITE, 1, coldkey="ck_target",
                        clean_rounds=5)],
        kw.pop("reds", []), ledger=ledger, **kw)


def test_escrow_absent_red_unknown_owner_stays_pending():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    r2 = _repay_round(ledger)  # no map, Red absent: owner unknown
    assert r2.adjusted_red.get(9, 0.0) == 0.0
    assert 9 not in r2.red_weights
    assert ledger.pending_bounties[0]["amount"] == pytest.approx(amount)


def test_escrow_reassigned_uid_new_owner_not_paid_not_destroyed():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    # UID 9 now belongs to ck_new_red; earner owns no UID.
    r2 = _repay_round(ledger, uid_coldkeys={9: "ck_new_red",
                                            10: "ck_target"})
    assert r2.adjusted_red.get(9, 0.0) == 0.0
    assert ledger.pending_bounties[0]["amount"] == pytest.approx(amount)


def test_escrow_new_owner_submitting_does_not_destroy():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    r2 = _repay_round(
        ledger,
        reds=[RedSubmission(9, canonical_hash(GOOD_REWRITE),
                            COUNTEREXAMPLE_ROWS, 2,
                            coldkey="ck_new_red")])
    assert r2.adjusted_red.get(9, 0.0) == 0.0
    assert ledger.pending_bounties[0]["amount"] == pytest.approx(amount)


def test_escrow_pays_earner_current_uid_after_reassignment():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    # UID 9 reassigned, but earner ck_old_red now owns UID 20.
    r2 = _repay_round(ledger, uid_coldkeys={9: "ck_new_red",
                                            10: "ck_target",
                                            20: "ck_old_red"})
    assert r2.adjusted_red[20] == pytest.approx(amount)
    assert r2.red_weights[20] == pytest.approx(amount)
    assert r2.adjusted_red.get(9, 0.0) == 0.0
    assert not ledger.pending_bounties


def test_escrow_absent_red_same_owner_still_paid_with_map():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    r2 = _repay_round(ledger, uid_coldkeys={9: "ck_old_red",
                                            10: "ck_target"})
    assert r2.adjusted_red[9] == pytest.approx(amount)
    assert not ledger.pending_bounties
