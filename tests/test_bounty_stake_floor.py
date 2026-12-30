"""Break stake floor (live007, 25 Dec 2026).

Live007: Red broke the staged buggy Blue (rows_differ) but bounty was
exactly 0. The buggy rewrite did not beat the standing best, so
provisional was 0 (below_min_saving_floor), slash was 0.5 x 0, and
the funded holdback bond (0.0280722) was never seized. A valid break
now puts stake = max(provisional, BREAK_STAKE_FLOOR=0.05) at risk:
slash at least 0.025, nominal bounty at least 0.02, payable still
capped at 0.8 x slash actually collected from the bond. Fresh
bondless Blue still pays 0 now; two-coldkey self-farming still
collects nothing; established self-attack still nets negative
(payable <= 0.8 x seized < seized).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (
    BREAK_STAKE_FLOOR, BlueSubmission, RedSubmission, break_stake,
    mechanism_config, scaled_red_bounty, score_round,
)
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, BUGGY_STATUS_REWRITE,
    COUNTEREXAMPLE_ROWS, DDL, GOOD_REWRITE, HIDDEN_DATABASES,
    ORIGINAL_SQL,
)

# Exact live007 counterexample and bond.
LIVE007_ROWS = {"customers": [[1, "x"]], "orders": [[0, 1, 0, "x"]]}
LIVE007_BOND = 0.028072218986604544


def _live007_round(ledger, blue_coldkey="est", red_coldkey="red"):
    """Standing best = GOOD, so buggy status rewrite earns 0."""
    return score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, BUGGY_STATUS_REWRITE, 1,
                        coldkey=blue_coldkey, clean_rounds=1)],
        [RedSubmission(2, canonical_hash(BUGGY_STATUS_REWRITE),
                       LIVE007_ROWS, 2, coldkey=red_coldkey)],
        ALLOWED_TABLES, ledger=ledger,
        standing_best={"task_id": None, "sql": GOOD_REWRITE,
                       "work": 1506})


def test_live007_established_bond_funds_bounty_at_zero_provisional():
    ledger = RewardDebtLedger(holdback={"ck:est": LIVE007_BOND})
    r = _live007_round(ledger)
    blue = r.receipts[0]
    red = r.receipts[1]
    assert blue["reason"] == "below_min_saving_floor"
    assert blue["provisional_reward"] == 0.0
    assert red["reason"] == "rows_differ"
    assert red["blue_provisional"] == 0.0
    assert red["break_stake"] == BREAK_STAKE_FLOOR == 0.05
    assert red["slash_nominal"] == pytest.approx(0.025)
    assert r.blue_scores[1] == pytest.approx(-0.025)
    assert r.slash_collected[1] == pytest.approx(0.025)
    assert r.red_scores[2] == pytest.approx(0.02)
    assert r.bounty_payable[2] == pytest.approx(0.02)
    assert r.bounty_escrowed[2] == pytest.approx(0.0)
    assert r.adjusted_red[2] == pytest.approx(0.02)
    assert r.red_weights[2] == pytest.approx(0.02)
    assert r.holdback["ck:est"] == pytest.approx(LIVE007_BOND - 0.025)
    assert r.debt == {}


def test_live007_fresh_blue_still_pays_zero():
    ledger = RewardDebtLedger()
    r = _live007_round(ledger)
    assert r.blue_scores[1] == pytest.approx(-0.025)
    assert r.slash_collected[1] == 0.0
    assert r.red_scores[2] == pytest.approx(0.02)      # nominal
    assert r.bounty_payable[2] == 0.0                  # funded by 0
    assert r.bounty_escrowed[2] == pytest.approx(0.02)
    assert r.adjusted_red[2] == 0.0
    assert 2 not in r.red_weights
    assert r.debt == {"ck:est": pytest.approx(0.025)}


def test_two_coldkey_zero_provisional_farming_collects_nothing():
    ledger = RewardDebtLedger()
    total_paid = 0.0
    for i in range(4):
        r = _live007_round(ledger, blue_coldkey=f"fresh{i}",
                           red_coldkey="attacker_red")
        assert r.bounty_payable[2] == 0.0
        assert r.adjusted_red[2] == 0.0
        total_paid += r.adjusted_red[2]
    assert total_paid == 0.0
    assert len(ledger.debt) == 4
    assert len(ledger.pending_bounties) == 4
    assert sum(p["amount"] for p in ledger.pending_bounties) == \
        pytest.approx(4 * 0.02)


def test_partial_bond_pays_only_from_collected_slash():
    ledger = RewardDebtLedger(holdback={"ck:est": 0.01})
    r = _live007_round(ledger)
    assert r.slash_collected[1] == pytest.approx(0.01)
    assert r.bounty_payable[2] == pytest.approx(0.008)   # 0.8 x 0.01
    assert r.bounty_escrowed[2] == pytest.approx(0.012)
    assert r.debt == {"ck:est": pytest.approx(0.015)}
    assert r.holdback == {}


def test_established_self_attack_at_stake_floor_nets_negative():
    # Attacker owns both coldkeys; bond drains by more than bounty
    # paid each round, then payable stops at exactly zero.
    ledger = RewardDebtLedger(holdback={"ck:est": LIVE007_BOND})
    total_payable = 0.0
    for _ in range(3):
        r = _live007_round(ledger, red_coldkey="attacker_red")
        seized = r.slash_collected[1]
        payable = r.bounty_payable[2]
        assert payable <= 0.8 * seized + 1e-12
        if seized > 0:
            assert payable - seized < 0
        total_payable += payable
    assert total_payable < LIVE007_BOND
    # Bond fully seized across the three rounds (0.025 + remainder).
    assert ledger.holdback.get("ck:est", 0.0) == pytest.approx(0.0)
    # After bond is exhausted a further break pays nothing now.
    ledger.holdback.clear()
    r = _live007_round(ledger, red_coldkey="attacker_red")
    assert r.bounty_payable[2] == 0.0


def test_escrowed_floor_bounty_released_on_real_repayment():
    ledger = RewardDebtLedger()
    r = _live007_round(ledger)
    assert r.adjusted_red[2] == 0.0 and ledger.pending_bounties
    # Same Blue coldkey earns honestly: earnings repay the 0.025
    # slash debt, releasing the escrowed 0.02 to the Red UID.
    r2 = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, GOOD_REWRITE, 1, coldkey="est")],
        [], ALLOWED_TABLES, ledger=ledger,
        uid_coldkeys={1: "est", 2: "red"})
    assert r2.adjusted_red[2] == pytest.approx(0.02)


def test_provisional_above_floor_stake_unchanged():
    # No standing best: buggy rewrite earns provisional > floor, so
    # stake is the provisional itself, exactly as before the fix.
    ledger = RewardDebtLedger(holdback={"ck:est": 0.5})
    r = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(1, BUGGY_REWRITE, 1, coldkey="est")],
        [RedSubmission(2, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1, coldkey="red")],
        ALLOWED_TABLES, ledger=ledger)
    provisional = r.receipts[0]["provisional_reward"]
    assert provisional > BREAK_STAKE_FLOOR
    assert r.receipts[1]["break_stake"] == pytest.approx(provisional)
    assert r.blue_scores[1] == pytest.approx(-0.5 * provisional)
    assert r.red_scores[2] == pytest.approx(0.4 * provisional)
    assert r.bounty_payable[2] == pytest.approx(
        min(r.red_scores[2], 0.8 * r.slash_collected[1]))


def test_break_stake_and_config():
    assert break_stake(0.0) == 0.05
    assert break_stake(0.03) == 0.05
    assert break_stake(0.4) == 0.4
    assert mechanism_config()["break_stake_floor"] == 0.05
    # Crowded-Blue scaling still shrinks the floor bounty.
    assert scaled_red_bounty(0.05, 3.0) == pytest.approx(0.4 * 0.05 / 3)
