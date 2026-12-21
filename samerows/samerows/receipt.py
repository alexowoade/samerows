"""Verification receipts: a canonical, recomputable hash over one
optimization result. Anyone holding the receipt fields can recompute
the hash and check it matches; the hash proves the fields were not
altered after issue, not that the rewrite is correct (the sandbox
verification behind `verified` is what speaks to correctness, and it
is adversarial testing on synthesized databases, not a proof)."""
from __future__ import annotations

import hashlib
import json

RECEIPT_FIELDS = (
    "original_sql", "rewrite_sql", "transforms", "work_before",
    "work_after", "verified",
)


def _canonical(receipt: dict) -> str:
    payload = {k: receipt.get(k) for k in RECEIPT_FIELDS}
    payload["transforms"] = list(payload.get("transforms") or [])
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def receipt_hash(receipt: dict) -> str:
    return hashlib.sha256(_canonical(receipt).encode()).hexdigest()


def make_receipt(original_sql: str, rewrite_sql: str, transforms,
                 work_before, work_after, verified: bool) -> dict:
    receipt = {
        "original_sql": original_sql,
        "rewrite_sql": rewrite_sql,
        "transforms": list(transforms or []),
        "work_before": work_before,
        "work_after": work_after,
        "verified": bool(verified),
    }
    receipt["receipt_hash"] = receipt_hash(receipt)
    return receipt


def verify_receipt(receipt: dict) -> bool:
    """True iff receipt_hash recomputes from the receipt's own fields."""
    if not isinstance(receipt, dict):
        return False
    claimed = receipt.get("receipt_hash")
    if not isinstance(claimed, str) or not claimed:
        return False
    return receipt_hash(receipt) == claimed
