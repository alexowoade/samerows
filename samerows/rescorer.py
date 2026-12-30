"""Independent rescorer: second-validator attestation for a round.

A second validator (or any independent party) takes a published
round receipt, re-executes score_round from the inputs embedded in
the receipt, and publishes a small attestation JSON. Anyone can
compare two attestations for the same receipt_hash and see whether
independent rescorers agree, without trusting the operator.

No wallet, no keys, no chain writes, no network: read-only local
recomputation. The attestation is hash-sealed (sha256 over its own
canonical JSON) so it cannot be edited after publication without
detection; it is NOT signed, because a label is not an identity.
Publish it from an account judges can attribute (GitHub issue,
signed commit) if identity matters.

Verdicts:
  agree        re-execution reproduced scores and both mechid
               weight rows within tolerance, and every other run
               check passed (skips allowed, listed).
  disagree     a check failed, or re-execution diffs exceed
               tolerance under the same DuckDB version the round
               recorded.
  inconclusive receipt lacks embedded inputs, or re-execution
               diffs under a DIFFERENT DuckDB version than the
               round recorded (logical work is version-dependent:
               demo baseline 26735 on 2.0.1 vs 33001 on 1.4.1), so
               the diff may be the version, not the operator.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from samerows.receipt_verify import verify_round_receipt

SCHEMA = "samerows-rescorer-attestation/v1"


def _attestation_hash(attestation: dict) -> str:
    payload = {k: v for k, v in attestation.items()
               if k != "attestation_hash"}
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def verify_attestation(attestation: dict) -> bool:
    """True when the attestation hash recomputes (unedited)."""
    claimed = attestation.get("attestation_hash")
    return bool(claimed) and claimed == _attestation_hash(attestation)


def rescore_receipt(receipt: dict, *, label: str = "anonymous",
                    chain_receipts=None, tolerance: float = 1e-9,
                    created_utc: str | None = None) -> dict:
    """Re-execute one receipt and return an attestation dict."""
    report, _exit = verify_round_receipt(
        receipt, chain_receipts=chain_receipts, reexecute=True,
        tolerance=tolerance)
    checks = {c["name"]: c for c in report["checks"]}
    reexec = checks.get("reexecution", {})
    receipt_duckdb = receipt.get("duckdb_version")
    local_duckdb = report.get("duckdb_version")
    version_match = (receipt_duckdb is not None
                     and receipt_duckdb == local_duckdb)
    failed = [name for name, c in checks.items()
              if c["status"] == "fail"]
    if report["verdict"] == "pass":
        verdict = "agree"
        reason = ("re-execution reproduced scores and both mechid "
                  "weight rows within tolerance")
    elif reexec.get("status") == "not_reexecutable" \
            or report["verdict"] == "insufficient_data":
        verdict = "inconclusive"
        reason = ("receipt does not embed enough inputs to "
                  "re-execute; nothing is claimed either way")
    elif failed == ["reexecution"] and not version_match:
        verdict = "inconclusive"
        reason = (f"re-execution diffs, but receipt recorded "
                  f"DuckDB {receipt_duckdb} and this rescorer runs "
                  f"{local_duckdb}; logical work is "
                  "version-dependent, so rerun under the recorded "
                  "version before calling it disagreement")
    else:
        verdict = "disagree"
        reason = "failed checks: " + ", ".join(sorted(failed))
    attestation = {
        "schema": SCHEMA,
        "rescorer_label": label,
        "created_utc": created_utc or datetime.now(
            timezone.utc).isoformat(timespec="seconds"),
        "round_id": receipt.get("round_id"),
        "receipt_hash": receipt.get("receipt_hash"),
        "verdict": verdict,
        "reason": reason,
        "tolerance": tolerance,
        "duckdb_version_receipt": receipt_duckdb,
        "duckdb_version_rescorer": local_duckdb,
        "checks": {name: c["status"]
                   for name, c in sorted(checks.items())},
        "diffs": reexec.get("diffs"),
        "claimed_baseline_work": reexec.get("claimed_baseline_work"),
        "reexecuted_baseline_work": reexec.get(
            "reexecuted_baseline_work"),
        "claimed_blue_weights_mechid_0": receipt.get(
            "blue_weights_mechid_0"),
        "claimed_red_weights_mechid_1": receipt.get(
            "red_weights_mechid_1"),
        "keys_used": False,
        "chain_writes": False,
    }
    attestation["attestation_hash"] = _attestation_hash(attestation)
    return attestation


def compare_attestations(a: dict, b: dict) -> dict:
    """Do two independent attestations agree about one receipt?"""
    problems = []
    for name, att in (("a", a), ("b", b)):
        if att.get("schema") != SCHEMA:
            problems.append(f"{name}: unknown schema "
                            f"{att.get('schema')!r}")
        elif not verify_attestation(att):
            problems.append(f"{name}: attestation_hash does not "
                            "recompute (edited after issue)")
    if a.get("receipt_hash") != b.get("receipt_hash"):
        problems.append("attestations are for different receipts")
    if problems:
        return {"comparison": "invalid", "problems": problems}
    same_verdict = a.get("verdict") == b.get("verdict")
    return {
        "comparison": "agree" if same_verdict else "disagree",
        "receipt_hash": a.get("receipt_hash"),
        "round_id": a.get("round_id"),
        "verdict_a": a.get("verdict"),
        "verdict_b": b.get("verdict"),
        "rescorer_a": a.get("rescorer_label"),
        "rescorer_b": b.get("rescorer_label"),
        "problems": [],
    }
