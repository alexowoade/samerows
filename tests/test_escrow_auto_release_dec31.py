"""Escrow auto-release edge (ClearNet retest, 30 Dec 2026).

If the target fully repaid slash debt while the old Red owner was
unknown, the escrow stayed pending but never auto-released when
that owner reappeared, because release was triggered only by a new
repayment and no debt remained to repay. Repayment funding is now
reserved on the entry (funded_amount, oldest first) and paid in the
first round the earning coldkey owns a known UID again.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (
    BlueSubmission, RedSubmission, mechanism_config, score_round)
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL)


def _round(blues, reds, **kw):
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
                       blues, reds, ALLOWED_TABLES, **kw)


def _escrow_ledger():
    """Fresh target broken by ck_old_red (UID 9): bounty escrowed."""
    ledger = RewardDebtLedger()
    _round([BlueSubmission(10, BUGGY_REWRITE, 1, coldkey="ck_target")],
           [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                          COUNTEREXAMPLE_ROWS, 1,
                          coldkey="ck_old_red")],
           ledger=ledger)
    assert len(ledger.pending_bounties) == 1
    assert ledger.pending_bounties[0]["funded_amount"] == 0.0
    return ledger


def _repay_unknown(ledger):
    """Target earns and fully repays; Red owner unknown that round."""
    return _round(
        [BlueSubmission(10, GOOD_REWRITE, 1, coldkey="ck_target",
                        clean_rounds=5)],
        [], ledger=ledger)


def test_full_repay_unknown_owner_then_return_auto_releases():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    r2 = _repay_unknown(ledger)
    # Debt fully repaid, nobody paid yet, funding reserved in full.
    assert not ledger.debt
    assert r2.adjusted_red.get(9, 0.0) == 0.0
    assert ledger.pending_bounties[0]["amount"] == pytest.approx(amount)
    assert ledger.pending_bounties[0]["funded_amount"] == \
        pytest.approx(amount)
    # Owner reappears next round; target does not repay again
    # (no debt left), yet the funded escrow auto-releases.
    r3 = _round(
        [BlueSubmission(10, GOOD_REWRITE, 1, coldkey="ck_target",
                        clean_rounds=5)],
        [], ledger=ledger,
        uid_coldkeys={9: "ck_old_red", 10: "ck_target"})
    assert r3.adjusted_red[9] == pytest.approx(amount)
    assert r3.red_weights[9] == pytest.approx(amount)
    assert not ledger.pending_bounties
    # No double pay on a further round.
    r4 = _round([], [], ledger=ledger,
                uid_coldkeys={9: "ck_old_red"})
    assert r4.adjusted_red.get(9, 0.0) == 0.0
    assert r4.red_weights == {0: 1.0}


def test_auto_release_pays_earner_new_uid_not_reassigned_old():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    _repay_unknown(ledger)
    # UID 9 reassigned to ck_new_red; earner returns as UID 20,
    # submitting nothing. Empty round still auto-releases to 20.
    r3 = _round([], [], ledger=ledger,
                uid_coldkeys={9: "ck_new_red", 20: "ck_old_red"})
    assert r3.adjusted_red[20] == pytest.approx(amount)
    assert r3.adjusted_red.get(9, 0.0) == 0.0
    assert not ledger.pending_bounties


def test_owner_return_without_any_repayment_pays_nothing():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    # No repayment ever funded the escrow: return creates no money.
    r2 = _round([], [], ledger=ledger,
                uid_coldkeys={9: "ck_old_red", 10: "ck_target"})
    assert r2.adjusted_red.get(9, 0.0) == 0.0
    assert ledger.pending_bounties[0]["amount"] == pytest.approx(amount)
    assert ledger.pending_bounties[0]["funded_amount"] == 0.0


def test_partial_funding_pays_funded_part_then_tops_up():
    ledger = RewardDebtLedger()
    ledger.escrow_bounty("ck:red", 9, "ck:target", 0.16,
                         red_coldkey="ck_red")
    unknown = lambda entry: None  # noqa: E731
    known = lambda entry: 20  # noqa: E731
    # Repay 0.10 at 0.8 per collected: 0.08 reserved, none paid.
    assert ledger.release_bounties(
        "ck:target", 0.10, 0.8, resolve_payee=unknown) == []
    entry = ledger.pending_bounties[0]
    assert entry["amount"] == pytest.approx(0.16)
    assert entry["funded_amount"] == pytest.approx(0.08)
    # Still unknown: sweep pays nothing, reservation intact.
    assert ledger.release_funded_bounties(resolve_payee=unknown) == []
    assert ledger.pending_bounties[0]["funded_amount"] == \
        pytest.approx(0.08)
    # Owner returns: funded part pays, remainder stays unfunded.
    released = ledger.release_funded_bounties(resolve_payee=known)
    assert released[0]["payee_uid"] == 20
    assert released[0]["amount"] == pytest.approx(0.08)
    entry = ledger.pending_bounties[0]
    assert entry["amount"] == pytest.approx(0.08)
    assert entry["funded_amount"] == 0.0
    # Second sweep cannot double-pay the reserved budget.
    assert ledger.release_funded_bounties(resolve_payee=known) == []
    # Later repayment tops up and pays the rest.
    released = ledger.release_bounties(
        "ck:target", 0.10, 0.8, resolve_payee=known)
    assert released[0]["amount"] == pytest.approx(0.08)
    assert not ledger.pending_bounties


def test_oldest_unknown_keeps_queue_place_over_later_known():
    ledger = RewardDebtLedger()
    ledger.escrow_bounty("ck:old", 9, "ck:target", 0.08,
                         red_coldkey="ck_old")
    ledger.escrow_bounty("ck:new", 11, "ck:target", 0.08,
                         red_coldkey="ck_new")
    payee = lambda e: 11 if e["red_coldkey"] == "ck_new" else None  # noqa: E731
    # Budget covers one entry: oldest first reserves it for the
    # unknown earner instead of jumping to the later known entry.
    assert ledger.release_bounties(
        "ck:target", 0.10, 0.8, resolve_payee=payee) == []
    first, second = ledger.pending_bounties
    assert first["funded_amount"] == pytest.approx(0.08)
    assert second["funded_amount"] == 0.0
    # Old earner returns as UID 20 and collects the reservation.
    released = ledger.release_funded_bounties(
        resolve_payee=lambda e: 20 if e["red_coldkey"] == "ck_old"
        else 11)
    assert [(r["payee_uid"], r["amount"]) for r in released] == \
        [(20, pytest.approx(0.08))]


def test_funded_amount_persists_across_save_load(tmp_path):
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    _repay_unknown(ledger)
    path = tmp_path / "ledger.json"
    ledger.save(path)
    loaded = RewardDebtLedger.load(path)
    assert loaded.pending_bounties[0]["funded_amount"] == \
        pytest.approx(amount)
    r = _round([], [], ledger=loaded,
               uid_coldkeys={9: "ck_old_red"})
    assert r.adjusted_red[9] == pytest.approx(amount)
    assert not loaded.pending_bounties


def test_legacy_entry_without_funded_amount_is_funded_then_paid():
    ledger = RewardDebtLedger()
    ledger.pending_bounties = [{
        "red_key": "ck:red", "red_uid": 9, "red_coldkey": "ck_red",
        "target_key": "ck:target", "amount": 0.08}]  # pre-fix shape
    assert ledger.release_bounties(
        "ck:target", 0.10, 0.8, resolve_payee=lambda e: None) == []
    assert ledger.pending_bounties[0]["funded_amount"] == \
        pytest.approx(0.08)
    released = ledger.release_funded_bounties(
        resolve_payee=lambda e: 9)
    assert released[0]["amount"] == pytest.approx(0.08)
    assert not ledger.pending_bounties


def test_auto_release_credit_repays_earner_debt_and_chains():
    ledger = _escrow_ledger()
    amount = ledger.pending_bounties[0]["amount"]
    _repay_unknown(ledger)
    # Earner meanwhile owes slash debt equal to the escrow, and a
    # second Red has an unfunded escrow against the earner.
    ledger.debt["ck:ck_old_red"] = amount
    ledger.escrow_bounty("ck:ck_other", 21, "ck:ck_old_red", 0.05,
                         red_coldkey="ck_other")
    r = _round([], [], ledger=ledger,
               uid_coldkeys={9: "ck_old_red", 21: "ck_other"})
    # Funded credit fully repays earner debt (adjusted 0); that
    # repayment is real collection and releases the second escrow
    # up to 0.8 x repaid, here its full 0.05.
    assert r.adjusted_red.get(9, 0.0) == 0.0
    assert "ck:ck_old_red" not in ledger.debt
    assert r.adjusted_red[21] == pytest.approx(0.05)
    assert not ledger.pending_bounties


def test_config_labels_escrow_release():
    assert mechanism_config()["escrow_release"] == \
        "funded_reserve_auto_release_on_owner_return"
