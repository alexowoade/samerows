"""Blue/Red round scoring.

Blue miners submit rewrites. Provisional reward is the fraction of logical
work saved against the baseline (original query or standing best, whichever
is lower), paid only at or above MIN_SAVING_FLOOR. Rewards stay locked
through the challenge window.

Red miners submit counterexample row sets against a revealed Blue rewrite.
Rows travel structurally to the worker, which checks table allowlist,
column counts and finite values, then inserts with parameterized
executemany under the declared DDL, so constraint violations fail to build
and earn zero. No SQL text is ever built from Red input.

Self-falsification must lose money in actual emission terms, not just raw
scores: a broken Blue scores -SLASH_FACTOR x provisional as coldkey-keyed
reward debt, the first valid Red earns BOUNTY_FACTOR x provisional, and
weights are capped proportional to score with the remainder routed to the
burn UID. A lone Red break therefore keeps only its small bounty share of
mechid 1 instead of normalizing to the whole Red pool. One earning hotkey
per coldkey is enforced here, with coldkeys supplied from metagraph state,
never self-reported.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

from .ledger import BURN_UID, RewardDebtLedger
from .sandbox import check_counterexample, evaluate_rewrite, original_work

BOUNTY_FACTOR = 0.4
SLASH_FACTOR = 0.5
MIN_SAVING_FLOOR = 0.05
MAX_COUNTEREXAMPLE_ROWS = 50


@dataclass
class BlueSubmission:
    uid: int
    sql: str
    commit_order: int
    coldkey: str = ""


@dataclass
class RedSubmission:
    uid: int
    target_canonical_hash: str
    rows_by_table: dict[str, list[list]]
    commit_order: int
    coldkey: str = ""


@dataclass
class RoundResult:
    scores: dict[int, float] = field(default_factory=dict)
    blue_scores: dict[int, float] = field(default_factory=dict)
    red_scores: dict[int, float] = field(default_factory=dict)
    weights: dict[int, float] = field(default_factory=dict)
    receipts: list[dict] = field(default_factory=list)
    adjusted_scores: dict[int, float] = field(default_factory=dict)
    debt: dict[str, float] = field(default_factory=dict)
    # Native dual mechanisms: mechid 0 = Blue, mechid 1 = Red.
    # Both always sum to 1.0 including the burn UID remainder.
    blue_weights: dict[int, float] = field(default_factory=dict)
    red_weights: dict[int, float] = field(default_factory=dict)
    new_standing_best_work: int | None = None


def _counterexample_hash(red: RedSubmission) -> str:
    payload = json.dumps(
        {"target": red.target_canonical_hash, "rows": red.rows_by_table},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _validate_counterexample(rows_by_table, allowed_tables) -> str | None:
    """Cheap structural checks before the worker; None means proceed."""
    if not isinstance(rows_by_table, dict):
        return "counterexample_not_object"
    allowed = {t.lower() for t in allowed_tables}
    total_rows = 0
    for table, rows in rows_by_table.items():
        if str(table).lower() not in allowed:
            return f"counterexample_table_not_allowed: {table}"
        if not isinstance(rows, list):
            return "counterexample_rows_not_list"
        total_rows += len(rows)
        for row in rows:
            if not isinstance(row, (list, tuple)):
                return "counterexample_row_not_list"
            for value in row:
                if isinstance(value, float) and not math.isfinite(value):
                    return "counterexample_non_finite_value"
                if isinstance(value, str) and value.strip().lower() in {
                        "nan", "inf", "+inf", "-inf",
                        "infinity", "-infinity"}:
                    return "counterexample_non_finite_value"
    if total_rows == 0 or total_rows > MAX_COUNTEREXAMPLE_ROWS:
        return "counterexample_size_out_of_bounds"
    return None


def score_round(
    original_sql: str,
    ddl: list[str],
    hidden_databases: list[list[str]],
    blues: list[BlueSubmission],
    reds: list[RedSubmission],
    allowed_tables: set[str],
    standing_best_work: int | None = None,
    ledger: RewardDebtLedger | None = None,
) -> RoundResult:
    baseline = original_work(original_sql, hidden_databases)
    if standing_best_work is not None:
        baseline = min(baseline, standing_best_work)
    result = RoundResult()
    seen_hashes: dict[str, int] = {}
    provisional: dict[int, float] = {}
    blue_work: dict[int, int] = {}
    blue_by_hash: dict[str, BlueSubmission] = {}
    earning_coldkeys: dict[str, int] = {}

    for blue in sorted(blues, key=lambda b: b.commit_order):
        ev = evaluate_rewrite(original_sql, blue.sql, hidden_databases, allowed_tables)
        receipt = {"role": "blue", "uid": blue.uid, "valid": ev.valid,
                   "reason": ev.reason, "logical_work": ev.logical_work,
                   "canonical_hash": ev.canonical_hash, "baseline_work": baseline}
        if not ev.valid:
            result.blue_scores[blue.uid] = 0.0
            result.receipts.append(receipt)
            continue
        if ev.canonical_hash in seen_hashes:
            receipt["reason"] = "duplicate_canonical_hash"
            result.blue_scores[blue.uid] = 0.0
            result.receipts.append(receipt)
            continue
        seen_hashes[ev.canonical_hash] = blue.uid
        blue_by_hash[ev.canonical_hash] = blue
        blue_work[blue.uid] = ev.logical_work
        saving = max(0.0, (baseline - ev.logical_work) / baseline) if baseline else 0.0
        if saving < MIN_SAVING_FLOOR:
            receipt["reason"] = "below_min_saving_floor"
            saving = 0.0
        elif blue.coldkey and earning_coldkeys.get(blue.coldkey, blue.uid) != blue.uid:
            receipt["reason"] = "coldkey_cap_one_earning_hotkey"
            saving = 0.0
        elif blue.coldkey:
            earning_coldkeys[blue.coldkey] = blue.uid
        provisional[blue.uid] = saving
        receipt["provisional_reward"] = saving
        result.receipts.append(receipt)

    broken: set[int] = set()
    seen_counterexamples: set[str] = set()
    for red in sorted(reds, key=lambda r: r.commit_order):
        receipt = {"role": "red", "uid": red.uid, "target": red.target_canonical_hash}
        result.red_scores.setdefault(red.uid, 0.0)
        target = blue_by_hash.get(red.target_canonical_hash)
        if target is None or target.uid in broken:
            receipt["reason"] = "target_missing_or_already_broken"
            result.receipts.append(receipt)
            continue
        digest = _counterexample_hash(red)
        if digest in seen_counterexamples:
            receipt["reason"] = "duplicate_counterexample"
            result.receipts.append(receipt)
            continue
        seen_counterexamples.add(digest)
        invalid = _validate_counterexample(red.rows_by_table, allowed_tables)
        if invalid:
            receipt["reason"] = invalid
            result.receipts.append(receipt)
            continue
        is_break, reason = check_counterexample(
            original_sql, target.sql, list(ddl), allowed_tables,
            rows_by_table=red.rows_by_table,
        )
        receipt["reason"] = reason
        if is_break:
            broken.add(target.uid)
            bounty = BOUNTY_FACTOR * provisional.get(target.uid, 0.0)
            if red.coldkey and earning_coldkeys.get(red.coldkey, red.uid) != red.uid:
                receipt["reason"] = "coldkey_cap_one_earning_hotkey"
                bounty = 0.0
            elif red.coldkey:
                earning_coldkeys[red.coldkey] = red.uid
            result.red_scores[red.uid] = result.red_scores.get(red.uid, 0.0) + bounty
            receipt["bounty"] = bounty
        result.receipts.append(receipt)

    for uid, reward in provisional.items():
        result.blue_scores[uid] = (
            -SLASH_FACTOR * reward if uid in broken else reward)

    # Combined view kept for API compatibility; blue/red stay separate so
    # a same-UID Red bounty is never overwritten by Blue settlement.
    for uid in set(result.blue_scores) | set(result.red_scores):
        result.scores[uid] = (result.blue_scores.get(uid, 0.0)
                              + result.red_scores.get(uid, 0.0))

    # Standing-best ratchet: only unbroken surviving rewrites lower it.
    candidates = [w for uid, w in blue_work.items() if uid not in broken]
    if standing_best_work is not None:
        candidates.append(standing_best_work)
    result.new_standing_best_work = min(candidates) if candidates else None

    # Debt keyed by coldkey when known, so hotkey rotation under the same
    # coldkey cannot whitewash a slash. Scores sharing a key settle once.
    coldkey_of: dict[int, str] = {}
    for sub in list(blues) + list(reds):
        if sub.coldkey:
            coldkey_of[sub.uid] = sub.coldkey

    def ledger_key(uid: int) -> str:
        return f"ck:{coldkey_of[uid]}" if uid in coldkey_of else f"uid:{uid}"

    keyed_scores: dict[str, float] = {}
    key_uids: dict[str, list[int]] = {}
    for uid, score in result.scores.items():
        key = ledger_key(uid)
        keyed_scores[key] = keyed_scores.get(key, 0.0) + score
        key_uids.setdefault(key, []).append(uid)
    active_ledger = ledger if ledger is not None else RewardDebtLedger()
    keyed_adjusted = active_ledger.apply(keyed_scores)
    result.adjusted_scores = {uid: 0.0 for uid in result.scores}
    for key, uids in key_uids.items():
        # Adjusted remainder goes to the earliest-committed uid on the key.
        result.adjusted_scores[sorted(uids)[0]] = keyed_adjusted.get(key, 0.0)
    result.debt = active_ledger.to_dict()

    # Capped weights with burn-UID sink on both mechanisms. Empty rounds
    # return {0: 1.0}; a lone small bounty never captures the whole pool.
    result.weights = RewardDebtLedger.capped_weights(result.adjusted_scores)
    blue_uids = {b.uid for b in blues}
    red_uids = {r.uid for r in reds}
    result.blue_weights = RewardDebtLedger.capped_weights(
        {u: v for u, v in result.adjusted_scores.items() if u in blue_uids})
    result.red_weights = RewardDebtLedger.capped_weights(
        {u: v for u, v in result.adjusted_scores.items() if u in red_uids})
    return result
