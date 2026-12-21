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
# Disposable-coldkey burn-in: a brand-new coldkey's provisional reward
# is capped at BURN_IN_FLOOR of its saving, ramping to full over
# BURN_IN_EPOCHS epochs / BURN_IN_CLEAN_ROUNDS clean rounds. First
# epoch R <= 0.1, so the largest possible Red bounty against it is
# 0.4 * 0.1 = 0.04 of the Red pool weight, below the observed
# testnet registration burn (0.43-0.54 test TAO) in pool-share terms;
# the validator must still calibrate epoch emission value against
# burn cost before mainnet, which is documented, not assumed.
BURN_IN_FLOOR = 0.1
BURN_IN_EPOCHS = 10
BURN_IN_CLEAN_ROUNDS = 5


def burn_in_multiplier(age_epochs: int | None,
                       clean_rounds: int | None) -> float:
    """Reward cap multiplier for a coldkey's age / clean history.

    Both None means the validator supplied no age data (local demo);
    production validators populate these from the metagraph, never
    from the miner. Either signal alone can drive the ramp; the
    slower of the two governs when both are present.
    """
    ratios = []
    if age_epochs is not None:
        ratios.append(max(0, age_epochs) / BURN_IN_EPOCHS)
    if clean_rounds is not None:
        ratios.append(max(0, clean_rounds) / BURN_IN_CLEAN_ROUNDS)
    if not ratios:
        return 1.0
    maturity = min(1.0, min(ratios))
    return BURN_IN_FLOOR + (1.0 - BURN_IN_FLOOR) * maturity


def scaled_red_bounty(reward: float, total_blue_provisional: float) -> float:
    """Bounty scaled by 1/max(1, S_B), S_B = total Blue provisional.

    Crowded-Blue threshold: without scaling, when S_B > 1 the Blue
    pool weight denominator grows while a lone Red bounty keeps its
    full capped share of mechid 1, so at a 50/50 split self-
    falsification can turn positive. Scaling the bounty by the same
    denominator keeps Red emission <= 0.5*0.4R/max(1,S_B) against a
    Blue slash worth 0.5*0.5R/max(1,S_B): negative for every S_B.
    """
    return BOUNTY_FACTOR * reward / max(1.0, total_blue_provisional)


def settle_provisional(entries: list[dict]) -> dict[int, float]:
    """Shared settlement core used by the Assay adapter.

    Entries: uid, quality (provisional saving), digest, commit_order,
    coldkey, history_digests. Earliest commit per digest earns,
    duplicates/replays/empty earn zero, quality below the saving
    floor earns zero, one earning hotkey per coldkey, weights capped
    score/max(1,total) with the remainder implicitly burned. This is
    the same floor/cap/burn logic score_round applies after SQL
    validation; Assay's abstraction carries no SQL, so the adapter
    feeds evaluate() quality in as provisional saving.
    """
    scores: dict[int, float] = {}
    seen: set[str] = set()
    earning_coldkeys: dict[str, int] = {}
    for entry in sorted(entries, key=lambda e: e.get("commit_order", 0)):
        uid = entry["uid"]
        quality = float(entry.get("quality", 0.0))
        digest = entry.get("digest", "")
        if quality < MIN_SAVING_FLOOR or not digest or digest in seen \
                or digest in entry.get("history_digests", set()):
            scores[uid] = 0.0
            continue
        seen.add(digest)
        coldkey = entry.get("coldkey", "")
        if coldkey and earning_coldkeys.get(coldkey, uid) != uid:
            scores[uid] = 0.0
            continue
        if coldkey:
            earning_coldkeys[coldkey] = uid
        scores[uid] = quality
    # Same cap as RewardDebtLedger.capped_weights, but Assay UIDs can
    # include 0, so no burn-UID entry is injected here; the unallocated
    # remainder is simply not assigned to any miner.
    total = sum(s for s in scores.values() if s > 0)
    denom = max(1.0, total)
    return {uid: (s / denom if s > 0 else 0.0)
            for uid, s in scores.items()}


@dataclass
class BlueSubmission:
    uid: int
    sql: str
    commit_order: int
    coldkey: str = ""
    # Validator-supplied from metagraph/ledger state, never self-reported.
    age_epochs: int | None = None
    clean_rounds: int | None = None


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
    # Role-aware debt-adjusted scores: adjusted_blue credits the exact
    # earning Blue UID, adjusted_red the exact earning Red UID. Weights
    # for mechid 0/1 are built strictly from these, never from the
    # combined dict filtered by UID membership (which leaked a Blue
    # score into mechid 1 when the same UID filed a dummy Red entry).
    adjusted_blue: dict[int, float] = field(default_factory=dict)
    adjusted_red: dict[int, float] = field(default_factory=dict)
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
    non_reveal_penalties: dict[int, float] | None = None,
    non_reveal_penalty_coldkeys: dict[int, str] | None = None,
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
        multiplier = burn_in_multiplier(blue.age_epochs, blue.clean_rounds)
        if saving > 0:
            saving = saving * multiplier
            receipt["burn_in_multiplier"] = multiplier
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
            total_blue = sum(provisional.values())
            bounty = scaled_red_bounty(
                provisional.get(target.uid, 0.0), total_blue)
            receipt["blue_provisional_total"] = total_blue
            receipt["bounty_scale"] = 1.0 / max(1.0, total_blue)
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

    penalties = non_reveal_penalties or {}
    # Combined view kept for API compatibility; blue/red stay separate so
    # a same-UID Red bounty is never overwritten by Blue settlement.
    for uid in set(result.blue_scores) | set(result.red_scores) | set(penalties):
        result.scores[uid] = (result.blue_scores.get(uid, 0.0)
                              + result.red_scores.get(uid, 0.0)
                              + penalties.get(uid, 0.0))

    # Standing-best ratchet: only unbroken surviving rewrites lower it.
    candidates = [w for uid, w in blue_work.items() if uid not in broken]
    if standing_best_work is not None:
        candidates.append(standing_best_work)
    result.new_standing_best_work = min(candidates) if candidates else None

    # Role-aware debt settlement. Debt is keyed by coldkey when known,
    # so hotkey rotation under the same coldkey cannot whitewash a
    # slash, but the adjusted remainder is credited to the exact UID
    # that earned it in that role. Blue settles first (a slash becomes
    # debt), then Red settles against whatever debt remains, so a
    # self-falsifier's bounty first repays its own slash. Settling the
    # combined dict and filtering by UID membership leaked Blue scores
    # into mechid 1 (dummy Red submission) and paid the lowest UID on
    # a shared coldkey instead of the earning UID; both are closed by
    # settling per (role, uid) in commit order.
    coldkey_of: dict[int, str] = {}
    for sub in list(blues) + list(reds):
        if sub.coldkey:
            coldkey_of[sub.uid] = sub.coldkey
    for uid, coldkey in (non_reveal_penalty_coldkeys or {}).items():
        if coldkey:
            coldkey_of.setdefault(uid, coldkey)

    def ledger_key(uid: int) -> str:
        return f"ck:{coldkey_of[uid]}" if uid in coldkey_of else f"uid:{uid}"

    active_ledger = ledger if ledger is not None else RewardDebtLedger()

    # Pass 1: slashes and non-reveal penalties enter coldkey debt
    # FIRST, so a penalised/slashed coldkey cannot earn on another
    # hotkey (or another role) later in this same round.
    for uid in sorted(result.blue_scores):
        if result.blue_scores[uid] < 0:
            active_ledger.apply({ledger_key(uid): result.blue_scores[uid]})
    for uid in sorted(penalties):
        if penalties[uid] < 0:
            active_ledger.apply({ledger_key(uid): penalties[uid]})

    def settle_positive(scores: dict[int, float],
                        subs: list) -> dict[int, float]:
        order = {s.uid: s.commit_order for s in subs}
        adjusted: dict[int, float] = {}
        for uid in sorted(scores, key=lambda u: (order.get(u, 0), u)):
            if scores[uid] > 0:
                key = ledger_key(uid)
                adjusted[uid] = active_ledger.apply({key: scores[uid]})[key]
            else:
                adjusted[uid] = 0.0
        return adjusted

    # Pass 2 Blue positives, Pass 3 Red positives, exact earning UID.
    result.adjusted_blue = settle_positive(result.blue_scores, blues)
    result.adjusted_red = settle_positive(result.red_scores, reds)
    result.adjusted_scores = {
        uid: result.adjusted_blue.get(uid, 0.0)
        + result.adjusted_red.get(uid, 0.0)
        for uid in set(result.adjusted_blue) | set(result.adjusted_red)
    }
    result.debt = active_ledger.to_dict()

    # Capped weights with burn-UID sink on both mechanisms, built
    # strictly from the role-adjusted dicts. Empty rounds return
    # {0: 1.0}; a lone small bounty never captures the whole pool.
    result.weights = RewardDebtLedger.capped_weights(result.adjusted_scores)
    result.blue_weights = RewardDebtLedger.capped_weights(result.adjusted_blue)
    result.red_weights = RewardDebtLedger.capped_weights(result.adjusted_red)
    return result
