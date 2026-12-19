"""Blue/Red round scoring.

Blue miners submit rewrites. Provisional reward is the fraction of logical
work saved against the baseline (original query or standing best, whichever
is lower). Rewards stay locked through the challenge window.

Red miners submit counterexample row sets against a revealed Blue rewrite.
The validator builds the database from declared DDL plus Red rows, so a
counterexample that violates keys or checks fails to build and earns zero.

Self-falsification must lose money: a broken Blue scores -SLASH_FACTOR x its
provisional reward as reward debt carried forward (on-chain weights cannot
be negative), while the first valid Red earns BOUNTY_FACTOR x provisional.
SLASH_FACTOR > BOUNTY_FACTOR, so Blue + Red together net negative.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from .ledger import RewardDebtLedger
from .sandbox import check_counterexample, evaluate_rewrite, original_work

BOUNTY_FACTOR = 0.4
SLASH_FACTOR = 0.5
MAX_COUNTEREXAMPLE_ROWS = 50


@dataclass
class BlueSubmission:
    uid: int
    sql: str
    commit_order: int


@dataclass
class RedSubmission:
    uid: int
    target_canonical_hash: str
    rows_by_table: dict[str, list[list]]
    commit_order: int


@dataclass
class RoundResult:
    scores: dict[int, float] = field(default_factory=dict)
    weights: dict[int, float] = field(default_factory=dict)
    receipts: list[dict] = field(default_factory=list)
    adjusted_scores: dict[int, float] = field(default_factory=dict)
    debt: dict[str, float] = field(default_factory=dict)
    # Native dual mechanisms: mechid 0 = Blue, mechid 1 = Red.
    blue_weights: dict[int, float] = field(default_factory=dict)
    red_weights: dict[int, float] = field(default_factory=dict)


def _counterexample_hash(red: RedSubmission) -> str:
    payload = json.dumps(
        {"target": red.target_canonical_hash, "rows": red.rows_by_table},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _build_setup(ddl: list[str], rows_by_table: dict[str, list[list]]) -> list[str] | None:
    total_rows = sum(len(rows) for rows in rows_by_table.values())
    if total_rows == 0 or total_rows > MAX_COUNTEREXAMPLE_ROWS:
        return None
    setup = list(ddl)
    for table, rows in rows_by_table.items():
        for row in rows:
            values = ", ".join(_literal(v) for v in row)
            setup.append(f"INSERT INTO {table} VALUES ({values})")
    return setup


def _literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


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
    blue_by_hash: dict[str, BlueSubmission] = {}

    for blue in sorted(blues, key=lambda b: b.commit_order):
        ev = evaluate_rewrite(original_sql, blue.sql, hidden_databases, allowed_tables)
        receipt = {"role": "blue", "uid": blue.uid, "valid": ev.valid,
                   "reason": ev.reason, "logical_work": ev.logical_work,
                   "canonical_hash": ev.canonical_hash, "baseline_work": baseline}
        if not ev.valid:
            result.scores[blue.uid] = 0.0
            result.receipts.append(receipt)
            continue
        if ev.canonical_hash in seen_hashes:
            receipt["reason"] = "duplicate_canonical_hash"
            result.scores[blue.uid] = 0.0
            result.receipts.append(receipt)
            continue
        seen_hashes[ev.canonical_hash] = blue.uid
        blue_by_hash[ev.canonical_hash] = blue
        saving = max(0.0, (baseline - ev.logical_work) / baseline) if baseline else 0.0
        provisional[blue.uid] = saving
        receipt["provisional_reward"] = saving
        result.receipts.append(receipt)

    broken: set[int] = set()
    seen_counterexamples: set[str] = set()
    for red in sorted(reds, key=lambda r: r.commit_order):
        receipt = {"role": "red", "uid": red.uid, "target": red.target_canonical_hash}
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
        setup = _build_setup(ddl, red.rows_by_table)
        if setup is None:
            receipt["reason"] = "counterexample_size_out_of_bounds"
            result.receipts.append(receipt)
            continue
        is_break, reason = check_counterexample(
            original_sql, target.sql, setup, allowed_tables
        )
        receipt["reason"] = reason
        if is_break:
            broken.add(target.uid)
            bounty = BOUNTY_FACTOR * provisional.get(target.uid, 0.0)
            result.scores[red.uid] = result.scores.get(red.uid, 0.0) + bounty
            receipt["bounty"] = bounty
        result.receipts.append(receipt)

    for uid, reward in provisional.items():
        if uid in broken:
            result.scores[uid] = -SLASH_FACTOR * reward
        else:
            result.scores[uid] = reward

    # Negative scores become reward debt; future positives repay debt
    # before any weight is set. Without a supplied ledger, a fresh one
    # still prevents negative weights this round.
    active_ledger = ledger if ledger is not None else RewardDebtLedger()
    result.adjusted_scores = active_ledger.apply(result.scores)
    result.debt = active_ledger.to_dict()
    result.weights = RewardDebtLedger.weights_from(result.adjusted_scores)
    blue_uids = {b.uid for b in blues}
    red_uids = {r.uid for r in reds}
    result.blue_weights = RewardDebtLedger.weights_from(
        {u: v for u, v in result.adjusted_scores.items() if u in blue_uids})
    result.red_weights = RewardDebtLedger.weights_from(
        {u: v for u, v in result.adjusted_scores.items() if u in red_uids})
    return result
