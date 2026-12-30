"""Verify a ValidatorLoop round receipt (neurons/validator_loop.py).

What is checked, and what each check can actually prove:

- receipt_hash: recomputed exactly as ValidatorLoop built it -
  sha256 of json.dumps(receipt, sort_keys=True, default=str) over the
  receipt WITHOUT receipt_hash/signature/signer_hotkey (those three
  are added after hashing). Proves the fields were not altered after
  the hash was taken; proves nothing about whether the round was run
  honestly.
- prev_receipt_hash linkage: against a supplied previous receipt or a
  chain directory. Proves ordering/continuity of the receipt chain.
- signature: sr25519 verification of the receipt_hash bytes against
  signer_hotkey, only when substrateinterface is installed. Without
  it the check reports "skipped", never "pass". Unsigned receipts and
  test: signers (HmacTestSigner) also report skipped with the reason.
- seed: rederived as derive_seed(block_hash, round_id) and compared.
- weights sanity: mechid 0/1 weight dicts are non-negative and sum
  to 1.0 (burn UID included).
- re-execution (opt-in): re-runs score_round and compares scores and
  weights by L1 diff. A ValidatorLoop receipt does NOT contain the
  original SQL, DDL or Blue/Red submissions, so re-execution needs
  them supplied (--task/--original-sql/--blue-sql ... in the CLI).
  Without enough inputs it reports not_reexecutable instead of
  faking a pass. Even with inputs, the comparison is only valid
  under the same DuckDB version and the same hidden databases the
  round used: logical work is DuckDB-version dependent (measured:
  demo original 26735 on DuckDB 2.0.1 vs 33001 on 1.4.1, good rewrite
  16000 on both), so the report always carries the local DuckDB
  version and the re-execution assumptions (fresh ledger, no
  standing-best, no coldkey/age data unless supplied in submissions).
  For task-bank schemas, hidden databases are regenerated via
  task_bank's derivation (the path scripts/run_live_round.py uses);
  a round scored against differently generated databases will not
  reproduce and is reported as a diff, not a pass.

Exit codes (CLI): 0 = every run check passed (skips allowed),
1 = a check failed, 2 = usage error / insufficient data to run a
requested check.
"""
from __future__ import annotations

import hashlib
import json

# Fields ValidatorLoop adds after hashing; excluded from recomputation.
_POST_HASH_FIELDS = ("receipt_hash", "signature", "signer_hotkey")
_WEIGHT_TOLERANCE = 1e-6


def derive_seed(block_hash: str, round_id: str) -> int:
    """Mirror of neurons.validator_loop.derive_seed.

    Duplicated (one line of hashing) so hash/seed verification works
    without importing the validator loop and its chain/httpx stack.
    A test asserts the two agree.
    """
    digest = hashlib.sha256(f"{block_hash}:{round_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def recompute_receipt_hash(receipt: dict) -> str:
    payload = {k: v for k, v in receipt.items()
               if k not in _POST_HASH_FIELDS}
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _check(name: str, status: str, detail: str = "", **extra) -> dict:
    return {"name": name, "status": status, "detail": detail, **extra}


def _duckdb_version() -> str | None:
    try:
        import duckdb
        return duckdb.__version__
    except Exception:
        return None


def _verify_signature(receipt: dict) -> dict:
    signature = receipt.get("signature")
    hotkey = receipt.get("signer_hotkey")
    if not signature or not hotkey:
        return _check("signature", "skipped",
                      "receipt is unsigned (signature/signer_hotkey "
                      "absent); hash checks still apply")
    if str(hotkey).startswith("test:"):
        return _check("signature", "skipped",
                      "signer_hotkey is a test: HmacTestSigner label, "
                      "not an sr25519 ss58 address; cannot verify "
                      "without the test secret")
    try:
        from substrateinterface import Keypair
    except ImportError:
        return _check("signature", "skipped",
                      "substrateinterface not installed (chain extra: "
                      "requirements-chain.txt); signature NOT verified")
    try:
        signature_bytes = bytes.fromhex(str(signature))
    except ValueError:
        return _check("signature", "fail",
                      "signature is not valid hex")
    # ValidatorLoop signs receipt_hash.encode() (the hex string bytes).
    try:
        ok = bool(Keypair(ss58_address=str(hotkey)).verify(
            str(receipt.get("receipt_hash", "")).encode(),
            signature_bytes))
    except Exception as exc:
        return _check("signature", "fail",
                      f"sr25519 verification errored: {exc}"[:200])
    return _check("signature", "pass" if ok else "fail",
                  "sr25519 signature over receipt_hash verified "
                  f"against signer_hotkey {hotkey}" if ok else
                  "sr25519 signature does not verify against "
                  f"signer_hotkey {hotkey}")


def _verify_prev(receipt: dict, prev: dict | None,
                 chain_receipts: list[dict] | None) -> list[dict]:
    claimed_prev = receipt.get("prev_receipt_hash", "")
    if prev is None and chain_receipts:
        for candidate in chain_receipts:
            if candidate.get("receipt_hash") == claimed_prev \
                    and claimed_prev:
                prev = candidate
                break
        if prev is None and claimed_prev:
            return [_check(
                "prev_receipt_hash", "fail",
                "prev_receipt_hash not found in supplied chain "
                f"directory ({len(chain_receipts)} receipts scanned)")]
    if prev is None:
        if not claimed_prev:
            return [_check("prev_receipt_hash", "pass",
                           "genesis receipt (empty prev_receipt_hash)")]
        return [_check("prev_receipt_hash", "skipped",
                       "prev_receipt_hash present but no --prev / "
                       "--chain-dir supplied; linkage not verified")]
    checks = []
    prev_recomputed = recompute_receipt_hash(prev)
    checks.append(_check(
        "prev_receipt_hash_valid",
        "pass" if prev_recomputed == prev.get("receipt_hash") else "fail",
        "previous receipt's own receipt_hash recomputes"
        if prev_recomputed == prev.get("receipt_hash") else
        "previous receipt's receipt_hash does NOT recompute "
        "(tampered or not a ValidatorLoop receipt)"))
    linked = claimed_prev == prev.get("receipt_hash")
    checks.append(_check(
        "prev_receipt_hash", "pass" if linked else "fail",
        "receipt.prev_receipt_hash == prev.receipt_hash" if linked
        else "receipt.prev_receipt_hash != prev.receipt_hash"))
    return checks


def _verify_weights(receipt: dict) -> dict:
    problems = []
    for field_name in ("blue_weights_mechid_0", "red_weights_mechid_1"):
        weights = receipt.get(field_name)
        if not isinstance(weights, dict) or not weights:
            problems.append(f"{field_name} missing/empty")
            continue
        try:
            values = [float(v) for v in weights.values()]
        except (TypeError, ValueError):
            problems.append(f"{field_name} has non-numeric weights")
            continue
        if any(v < 0 for v in values):
            problems.append(f"{field_name} has negative weights")
        if abs(sum(values) - 1.0) > _WEIGHT_TOLERANCE:
            problems.append(
                f"{field_name} sums to {sum(values)}, not 1.0")
    if problems:
        return _check("weights_sanity", "fail", "; ".join(problems))
    return _check("weights_sanity", "pass",
                  "mechid 0/1 weights non-negative, each sums to 1.0 "
                  "(burn UID remainder included)")


def _l1_diff(claimed: dict, actual: dict) -> float:
    keys = set(claimed) | set(actual)
    return sum(abs(float(claimed.get(k, 0.0))
                   - float(actual.get(k, 0.0))) for k in keys)


def _reexecute(receipt: dict, *, task_name=None, task_seed=0,
               original_sql=None, ddl=None, allowed_tables=None,
               blue_submissions=None, red_submissions=None,
               hidden_databases=None, tolerance=1e-9) -> dict:
    """Re-run score_round; not_reexecutable when inputs are missing."""
    # Inputs may be embedded in a future/other receipt shape.
    original_sql = original_sql or receipt.get("original_sql")
    ddl = ddl or receipt.get("ddl")
    embedded_blues = receipt.get("blue_submissions") or []
    if blue_submissions and embedded_blues:
        # Caller-supplied SQL wins; burn-in/identity inputs the caller
        # omitted come from the receipt's embedded submissions.
        by_uid = {int(b["uid"]): b for b in embedded_blues}
        merged = []
        for sub in blue_submissions:
            base = dict(by_uid.get(int(sub["uid"]), {}))
            base.update({k: v for k, v in sub.items()
                         if v is not None})
            merged.append(base)
        blue_submissions = merged
    else:
        blue_submissions = blue_submissions or embedded_blues
    red_submissions = red_submissions or receipt.get("red_submissions") \
        or []
    task = None
    if task_name == "demo":
        from samerows.tasks import ALLOWED_TABLES, DDL, ORIGINAL_SQL
        original_sql = original_sql or ORIGINAL_SQL
        ddl = ddl or list(DDL)
        allowed_tables = allowed_tables or set(ALLOWED_TABLES)
        if hidden_databases is None and receipt.get("seed") is not None:
            from samerows.generator import generate_databases
            hidden_databases = generate_databases(
                int(receipt["seed"]), count=3)
    elif task_name:
        from samerows.task_bank import task_for_schema
        task = task_for_schema(task_name, task_seed)
        original_sql = original_sql or task.original_sql
        ddl = ddl or list(task.ddl)
        allowed_tables = allowed_tables or set(task.allowed_tables)
        if hidden_databases is None and receipt.get("seed") is not None:
            hidden_databases = task.hidden_databases(
                data_seed=int(receipt["seed"]))
    if hidden_databases is None and ddl \
            and receipt.get("seed") is not None:
        # Generic derivation: ValidatorLoop receipts embed seed + DDL,
        # so hidden databases re-derive without a --task flag (the
        # demo DDL without histograms takes the generator's demo
        # path, matching how the loop generated them).
        from samerows.generator import generate_databases
        hidden_databases = generate_databases(
            int(receipt["seed"]), count=3, ddl=list(ddl))
    missing = []
    if not original_sql:
        missing.append("original_sql (--task or --original-sql)")
    if not ddl:
        missing.append("ddl (--task or --ddl-file)")
    if not blue_submissions:
        missing.append("blue submissions (--blue-sql); this receipt "
                       "does not embed them")
    if hidden_databases is None:
        missing.append("hidden databases (derived from receipt seed "
                       "only for --task demo/<bank schema>, or supply "
                       "--hidden-db-file)")
    if missing:
        return _check(
            "reexecution", "not_reexecutable",
            "insufficient data to re-execute; missing: "
            + "; ".join(missing)
            + ". Current ValidatorLoop receipts embed SQL/DDL/"
              "submissions/seed; legacy or summary receipts may not, "
              "and that is reported, not faked.")
    if not allowed_tables:
        # Derive from DDL table names.
        import sqlglot
        from sqlglot import exp
        allowed_tables = set()
        for stmt in ddl:
            tree = sqlglot.parse_one(stmt, read="duckdb")
            if tree is not None and isinstance(tree.this, exp.Schema):
                allowed_tables.add(tree.this.this.name.lower())

    from samerows.mechanism import BlueSubmission, RedSubmission, \
        score_round
    blues = [BlueSubmission(
        uid=int(b["uid"]), sql=b["sql"],
        commit_order=int(b.get("commit_order", i + 1)),
        coldkey=b.get("coldkey", ""),
        age_epochs=b.get("age_epochs"),
        clean_rounds=b.get("clean_rounds"))
        for i, b in enumerate(blue_submissions)]
    reds = [RedSubmission(
        uid=int(r["uid"]),
        target_canonical_hash=r["target_canonical_hash"],
        rows_by_table=r.get("rows_by_table", {}),
        commit_order=int(r.get("commit_order", i + 1)),
        coldkey=r.get("coldkey", ""))
        for i, r in enumerate(red_submissions)]
    # Exact replay when the receipt embeds its inputs: ledger state
    # before (debt/holdback/escrow), standing best before, penalties.
    from samerows.ledger import RewardDebtLedger
    ledger = None
    if isinstance(receipt.get("ledger_before"), dict):
        before = receipt["ledger_before"]
        ledger = RewardDebtLedger.from_dict(before.get("debt"))
        ledger.holdback = dict(before.get("holdback") or {})
        ledger.pending_bounties = list(
            before.get("pending_bounties") or [])
    penalties = {int(k): float(v) for k, v in
                 (receipt.get("non_reveal_penalties_input")
                  or {}).items()}
    penalty_coldkeys = {int(k): v for k, v in
                        (receipt.get("non_reveal_penalty_coldkeys")
                         or {}).items()}
    try:
        result = score_round(
            original_sql, list(ddl), hidden_databases,
            blues, reds, set(allowed_tables),
            standing_best=receipt.get("standing_best_before"),
            task_id=receipt.get("task_id") or "",
            ledger=ledger,
            non_reveal_penalties=penalties or None,
            non_reveal_penalty_coldkeys=penalty_coldkeys or None,
            uid_coldkeys=({int(k): v for k, v in
                           receipt["uid_coldkeys"].items()}
                          if isinstance(receipt.get("uid_coldkeys"),
                                        dict) else None))
    except Exception as exc:
        return _check("reexecution", "fail",
                      f"score_round raised during re-execution: {exc}"
                      [:300],
                      duckdb_version=_duckdb_version())
    diffs = {
        "blue_scores_l1": _l1_diff(
            receipt.get("blue_scores", {}),
            {str(k): v for k, v in result.blue_scores.items()}),
        "red_scores_l1": _l1_diff(
            receipt.get("red_scores", {}),
            {str(k): v for k, v in result.red_scores.items()}),
        "blue_weights_mechid_0_l1": _l1_diff(
            receipt.get("blue_weights_mechid_0", {}),
            {str(k): v for k, v in result.blue_weights.items()}),
        "red_weights_mechid_1_l1": _l1_diff(
            receipt.get("red_weights_mechid_1", {}),
            {str(k): v for k, v in result.red_weights.items()}),
    }
    claimed_baseline = next(
        (r.get("baseline_work") for r in receipt.get("receipts", [])
         if isinstance(r, dict) and r.get("baseline_work") is not None),
        None)
    actual_baseline = next(
        (r.get("baseline_work") for r in result.receipts
         if r.get("baseline_work") is not None), None)
    max_diff = max(diffs.values()) if diffs else 0.0
    ok = max_diff <= tolerance
    detail = (
        f"max L1 diff {max_diff:.3g} (tolerance {tolerance:.3g}); "
        f"baseline_work claimed={claimed_baseline} "
        f"reexecuted={actual_baseline}; DuckDB "
        f"{_duckdb_version()} - L1 comparison is only valid under "
        "the same DuckDB version and same hidden databases as the "
        "original round (logical work is version-dependent). "
        "Assumptions: ledger/standing-best as embedded in receipt "
        "(legacy receipts without them replay fresh, so bounty "
        "payable may escrow and weights differ), "
        "coldkey/age only as supplied in submissions"
        + ("" if red_submissions else
           "; no Red submissions supplied, so a round where Red "
           "broke a Blue will not reproduce blue scores"))
    return _check("reexecution", "pass" if ok else "fail", detail,
                  diffs=diffs, duckdb_version=_duckdb_version(),
                  claimed_baseline_work=claimed_baseline,
                  reexecuted_baseline_work=actual_baseline)


def verify_round_receipt(receipt, *, prev=None, chain_receipts=None,
                         reexecute=False, **reexecute_kwargs):
    """Return (report_dict, exit_code) for one receipt dict."""
    if not isinstance(receipt, dict):
        return ({"verdict": "insufficient_data",
                 "checks": [_check("receipt_shape", "fail",
                                   "receipt is not a JSON object")]},
                2)
    checks = []
    # Small optimization receipt (samerows.receipt.make_receipt) has a
    # different, field-subset hash; detect and verify it as itself
    # rather than misapplying the ValidatorLoop construction.
    if "round_id" not in receipt and "original_sql" in receipt \
            and "rewrite_sql" in receipt:
        from samerows.receipt import verify_receipt as _verify_small
        ok = _verify_small(receipt)
        checks.append(_check(
            "receipt_hash", "pass" if ok else "fail",
            "samerows.receipt field-subset hash recomputes" if ok
            else "samerows.receipt field-subset hash does NOT "
                 "recompute"))
        verdict = "pass" if ok else "fail"
        return ({"verdict": verdict, "receipt_kind": "optimization",
                 "duckdb_version": _duckdb_version(),
                 "checks": checks}, 0 if ok else 1)

    # Summary files (docs/LIVE_ROUND_005.json) carry a receipt_hash
    # but not the full hashed receipt; that is insufficient data,
    # not a tamper failure.
    core = ("seed", "blue_scores", "blue_weights_mechid_0",
            "red_weights_mechid_1", "prev_receipt_hash")
    if receipt.get("receipt_hash") and not all(k in receipt for k in core):
        return ({"verdict": "insufficient_data",
                 "receipt_kind": "summary",
                 "round_id": receipt.get("round_id"),
                 "receipt_hash": receipt.get("receipt_hash"),
                 "duckdb_version": _duckdb_version(),
                 "checks": [_check(
                     "receipt_shape", "skipped",
                     "summary file, not the full ValidatorLoop "
                     "receipt; hash/signature/seed cannot be "
                     "recomputed from a summary. Full receipts for "
                     "live001-live005 are in the repo (receipts/, "
                     "receipts_live/, receipts_live004/, "
                     "receipts_live005/); live006-live008 are "
                     "summary-only until the operator publishes the "
                     "full round receipts")]}, 2)

    claimed_hash = receipt.get("receipt_hash")
    if not claimed_hash:
        checks.append(_check("receipt_hash", "fail",
                             "receipt has no receipt_hash field"))
    else:
        recomputed = recompute_receipt_hash(receipt)
        checks.append(_check(
            "receipt_hash",
            "pass" if recomputed == claimed_hash else "fail",
            "sha256 of canonical JSON excluding receipt_hash/"
            "signature/signer_hotkey recomputes to receipt_hash"
            if recomputed == claimed_hash else
            "recomputed hash does NOT match receipt_hash "
            "(fields altered after hashing, or not a ValidatorLoop "
            "receipt)"))
    checks.extend(_verify_prev(receipt, prev, chain_receipts))
    checks.append(_verify_signature(receipt))
    if receipt.get("block_hash") and receipt.get("round_id") \
            and receipt.get("seed") is not None:
        expected = derive_seed(str(receipt["block_hash"]),
                               str(receipt["round_id"]))
        checks.append(_check(
            "seed", "pass" if expected == receipt["seed"] else "fail",
            "seed == derive_seed(block_hash, round_id)"
            if expected == receipt["seed"] else
            f"seed {receipt['seed']} != derive_seed(block_hash, "
            f"round_id) {expected}"))
    else:
        checks.append(_check("seed", "skipped",
                             "block_hash/round_id/seed not all present"))
    checks.append(_verify_weights(receipt))
    if reexecute:
        checks.append(_reexecute(receipt, **reexecute_kwargs))
    else:
        checks.append(_check("reexecution", "skipped",
                             "not requested (--reexecute)"))

    statuses = [c["status"] for c in checks]
    if "fail" in statuses:
        verdict, exit_code = "fail", 1
    elif "not_reexecutable" in statuses:
        verdict, exit_code = "insufficient_data", 2
    else:
        verdict, exit_code = "pass", 0
    report = {
        "verdict": verdict,
        "receipt_kind": "validator_round",
        "round_id": receipt.get("round_id"),
        "receipt_hash": claimed_hash,
        "duckdb_version": _duckdb_version(),
        "checks": checks,
    }
    return report, exit_code
