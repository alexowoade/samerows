"""5-7 pack, 30 Dec 2026: independent rescorer, baseline framing,
measured Postgres parity wording."""
import copy
import json
from pathlib import Path

from samerows.rescorer import (compare_attestations, rescore_receipt,
                               verify_attestation)

ROOT = Path(__file__).resolve().parents[1]


def _live013():
    return json.loads(
        (ROOT / "receipts" / "round_live013.json").read_text())


def test_rescorer_agrees_on_live013():
    att = rescore_receipt(_live013(), label="test",
                          created_utc="2026-12-30T00:00:00+00:00")
    assert att["verdict"] == "agree"
    assert att["diffs"] == {"blue_scores_l1": 0.0,
                            "red_scores_l1": 0.0,
                            "blue_weights_mechid_0_l1": 0.0,
                            "red_weights_mechid_1_l1": 0.0}
    assert att["keys_used"] is False
    assert att["chain_writes"] is False
    assert verify_attestation(att)


def test_rescorer_disagrees_on_tampered_receipt():
    receipt = _live013()
    receipt["red_weights_mechid_1"] = {"0": 0.5, "2": 0.5}
    att = rescore_receipt(receipt, label="test")
    assert att["verdict"] == "disagree"


def test_rescorer_inconclusive_on_summary():
    att = rescore_receipt({"round_id": "x", "receipt_hash": "ab"},
                          label="test")
    assert att["verdict"] == "inconclusive"


def test_compare_attestations_and_edit_detection():
    a = rescore_receipt(_live013(), label="a",
                        created_utc="2026-12-30T00:00:00+00:00")
    b = copy.deepcopy(a)
    b["rescorer_label"] = "b"
    from samerows.rescorer import _attestation_hash
    b["attestation_hash"] = _attestation_hash(b)
    assert compare_attestations(a, b)["comparison"] == "agree"
    edited = copy.deepcopy(a)
    edited["verdict"] = "disagree"  # hash no longer recomputes
    assert compare_attestations(a, edited)["comparison"] == "invalid"


def test_baseline_earns_nothing_framing_present():
    for rel in ("README.md", "docs/PITCH.md",
                "docs/INCENTIVE_DESIGN.md", "site/index.html"):
        text = (ROOT / rel).read_text()
        assert "Baseline earns nothing" in text, rel
    readme = (ROOT / "README.md").read_text()
    assert "standing best" in readme
    assert "burns to UID 0" in readme


def test_measured_parity_numbers_consistent():
    for rel in ("README.md", "docs/WAREHOUSE_PARITY.md",
                "site/index.html", "docs/LIMITATIONS.md"):
        text = (ROOT / rel).read_text()
        assert "0.822" in text and "0.959" in text, rel
        assert "not yet measured" not in text.lower() or \
            rel == "docs/WAREHOUSE_PARITY.md", rel
