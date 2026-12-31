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
scores: a broken Blue scores -SLASH_FACTOR x stake, the first valid
Red earns a nominal BOUNTY_FACTOR x stake bounty, and weights are
capped proportional to score with the remainder routed to the burn UID.
Stake is max(provisional, BREAK_STAKE_FLOOR): a valid break always puts
at least the minimum saving floor at risk, even when the rewrite earned
zero for failing to beat the standing best (live007: rows_differ with
provisional 0 paid Red exactly 0 despite a funded holdback bond, which
made breaking a non-earning incorrect rewrite worthless). The floor
stake is collected from the holdback bond first, exactly like any other
slash, so a fresh bondless Blue still funds no payable bounty.

Two-coldkey self-farming fix: slash debt against an abandonable fresh
Blue coldkey is NOT collected money, so it does not fund a bounty.
Blue earnings are partly withheld into a per-coldkey holdback bond
(HOLDBACK_FRACTION of each adjusted earning, up to HOLDBACK_CAP).
When a Blue is broken the slash is collected first by seizing that
bond; bounty payable now is capped at BOUNTY_PER_COLLECTED_SLASH
(0.8 = 0.4/0.5) x slash actually collected, and any remainder is
escrowed in the ledger, released only as the target coldkey repays
slash debt from later earnings; repayment funding is reserved on the
escrow entry even if the earning Red coldkey owns no known UID that
round, and auto-releases when that coldkey owns a UID again. A fresh
Blue fed to a second Red coldkey pays the attacker exactly zero.
One earning hotkey per coldkey is enforced here, with coldkeys
supplied from metagraph state, never self-reported.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

from .ledger import BURN_UID, RewardDebtLedger
from .sandbox import (check_counterexample, duckdb_version,
                      evaluate_rewrite, original_work,
                      pinned_duckdb_version)

BOUNTY_FACTOR = 0.4
SLASH_FACTOR = 0.5
MIN_SAVING_FLOOR = 0.05
# Minimum stake a valid Red break puts at risk, in provisional-reward
# units: stake = max(provisional, BREAK_STAKE_FLOOR), so slash is at
# least 0.5 x 0.05 = 0.025 and nominal bounty at least 0.4 x 0.05 =
# 0.02 even when provisional is 0 (below saving floor / standing best
# not beaten). Payable still requires slash actually collected from
# the holdback bond (cap 0.8 x collected), so the floor creates no
# money from a fresh coldkey: bondless break pays 0 now, nominal
# bounty escrows against real debt repayment only. Self-attack stays
# negative because payable <= 0.8 x seized < seized whenever seized
# is positive, at any provisional including zero.
BREAK_STAKE_FLOOR = MIN_SAVING_FLOOR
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
# Holdback bond: fraction of each adjusted Blue earning withheld,
# capped per coldkey at the largest possible slash (0.5 x R, R<=1).
HOLDBACK_FRACTION = 0.5
HOLDBACK_CAP = 0.5
# Fraction of the PRE-ROUND bond returned to a Blue on each clean
# earning round. A bond that is never returned is dead money, and
# self-attack then recovers 80% of dead value; with release, the
# bond has opportunity value the attacker forfeits. Pre-round only,
# so a first earning round withholds exactly as before.
HOLDBACK_RELEASE_FRACTION = 0.25
# Winner-take-all Blue payout: one task has one saving to pay for,
# and only the best unbroken rewrite (lowest logical work, earliest
# commit on a tie) earns it. Proportional common-saving sharing
# capped the total but left crowding-out: N padded copies under N
# coldkeys took most of the capped saving and diluted the honest
# best rewrite toward zero without ever beating it. Winner-take-all
# removes dilution at every padding level: a copy earns only by
# actually beating the best work, in which case it IS the best
# rewrite. Tradeoff, stated plainly: the second honest rewrite
# earns 0 that round. A broken neighbour cannot win, so it cannot
# block or dilute a survivor; its stake/slash stay at pre-payout
# provisional (peer audit issue #1, finding 1). The winner is picked
# by logical work, not provisional, so an aged padded copy cannot
# outrank a fresh honest best rewrite through burn-in alone; the
# winner still keeps its own burn-in-scaled provisional.
BLUE_PAYOUT = "winner_take_all_best_unbroken"
# Escrow release: repayment budget is reserved on the pending entry
# (funded_amount, oldest first) even when the earning Red coldkey
# owns no known UID that round, and a funded entry auto-releases in
# the first later round where that coldkey owns a UID again. Without
# the reserve, a target that fully repaid while the earner was absent
# stranded the escrow forever: no debt remained, so no later
# repayment could ever trigger release (ClearNet retest edge).
ESCROW_RELEASE = "funded_reserve_auto_release_on_owner_return"
# Bounty payable per unit of slash actually collected (0.4R / 0.5R).
BOUNTY_PER_COLLECTED_SLASH = BOUNTY_FACTOR / SLASH_FACTOR


def mechanism_config() -> dict:
    """Every parameter that changes scoring, for receipt config hash.

    Includes the pinned AND installed DuckDB versions: logical work
    differs across DuckDB versions, so a config hash that omitted the
    engine could not distinguish two different scoring setups.
    """
    try:
        from importlib import metadata
        sqlglot_version = metadata.version("sqlglot")
    except Exception:
        sqlglot_version = None
    return {
        "bounty_factor": BOUNTY_FACTOR,
        "slash_factor": SLASH_FACTOR,
        "min_saving_floor": MIN_SAVING_FLOOR,
        "break_stake_floor": BREAK_STAKE_FLOOR,
        "burn_in_floor": BURN_IN_FLOOR,
        "burn_in_epochs": BURN_IN_EPOCHS,
        "burn_in_clean_rounds": BURN_IN_CLEAN_ROUNDS,
        "holdback_fraction": HOLDBACK_FRACTION,
        "holdback_cap": HOLDBACK_CAP,
        "holdback_release_fraction": HOLDBACK_RELEASE_FRACTION,
        "blue_payout": BLUE_PAYOUT,
        "escrow_release": ESCROW_RELEASE,
        "bounty_per_collected_slash": BOUNTY_PER_COLLECTED_SLASH,
        "duckdb_pinned": pinned_duckdb_version(),
        "duckdb_installed": duckdb_version(),
        "sqlglot_version": sqlglot_version,
    }


def config_hash() -> str:
    payload = json.dumps(mechanism_config(), sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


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


def scaled_red_bounty(stake: float, total_blue_provisional: float) -> float:
    """Bounty scaled by 1/max(1, S_B), S_B = total Blue provisional.

    Stake is max(provisional, BREAK_STAKE_FLOOR) for the broken Blue.
    Crowded-Blue threshold: without scaling, when S_B > 1 the Blue
    pool weight denominator grows while a lone Red bounty keeps its
    full capped share of mechid 1, so at a 50/50 split self-
    falsification can turn positive. Scaling the bounty by the same
    denominator keeps Red emission <= 0.5*0.4*stake/max(1,S_B)
    against a Blue slash worth 0.5*0.5*stake/max(1,S_B): negative
    for every S_B, including provisional 0 at the stake floor.
    """
    return BOUNTY_FACTOR * stake / max(1.0, total_blue_provisional)


def break_stake(provisional: float) -> float:
    """Stake a valid break puts at risk for one Blue submission."""
    return max(provisional, BREAK_STAKE_FLOOR)


def settle_provisional(entries: list[dict]) -> dict[int, float]:
    """Shared settlement core used by the Assay adapter.

    Entries: uid, quality (provisional saving), digest, commit_order,
    coldkey, history_digests. Earliest commit per digest is eligible,
    duplicates/replays/empty earn zero, quality below the saving
    floor earns zero, one earning hotkey per coldkey, then
    winner-take-all: only the highest-quality eligible entry earns
    (earliest commit on a tie), every other eligible entry earns
    zero, so padded copies cannot crowd out the best rewrite. This
    is the same floor/winner/burn logic score_round applies after
    SQL validation (there the winner is lowest logical work);
    Assay's abstraction carries no SQL or work, so the adapter feeds
    evaluate() quality in as provisional saving and quality ranks.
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
    # Winner-take-all over eligible entries: highest quality wins,
    # earliest commit breaks a tie (entries were visited in commit
    # order, and dict preserves it). Losers earn exactly zero.
    eligible = [uid for uid, s in scores.items() if s > 0]
    if eligible:
        winner = max(eligible, key=lambda u: scores[u])
        scores = {uid: (s if uid == winner else 0.0)
                  for uid, s in scores.items()}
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
    # Per-task standing best: {task_id, sql, work} where work was
    # measured on THIS round's databases (rerun), never carried
    # across different databases/tasks as a bare number.
    new_standing_best: dict | None = None
    standing_best_rerun_work: int | None = None
    task_id: str = ""
    # Bounty actually payable now (funded by collected slash) vs
    # nominal red_scores; remainder sits in ledger escrow.
    bounty_payable: dict[int, float] = field(default_factory=dict)
    bounty_escrowed: dict[int, float] = field(default_factory=dict)
    slash_collected: dict[int, float] = field(default_factory=dict)
    holdback: dict[str, float] = field(default_factory=dict)
    pending_bounties: list[dict] = field(default_factory=list)
    duckdb_version: str | None = None
    config_hash: str = ""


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
    task_id: str = "",
    standing_best: dict | None = None,
    standing_screener=None,
    uid_coldkeys: dict[int, str] | None = None,
) -> RoundResult:
    """Score one round.

    standing_best is per-task: {"task_id", "sql", "work"} from a
    previous round of the SAME task. Its SQL is rerun on this round's
    hidden databases and only that rerun work can lower the baseline;
    work numbers are never compared across different databases.
    standing_best_work (bare number, legacy) is accepted for API
    compatibility but deliberately NOT used as a baseline: without
    the SQL there is nothing honest to rerun.

    uid_coldkeys is the validator's metagraph uid -> coldkey map for
    ALL registered UIDs, not just this round's submitters. Escrowed
    bounties are released only to a UID currently owned by the
    coldkey that earned them; when that coldkey's current UID is
    unknown (absent Red, no map entry) the escrow stays pending
    instead of crediting whoever now holds the old UID, with any
    repayment funding reserved on the entry (funded_amount) so it
    auto-releases when the earner owns a UID again, even if the
    target's debt is already fully repaid by then.
    """
    if not task_id:
        task_id = hashlib.sha256(
            (original_sql + "\n" + "\n".join(ddl)).encode()
        ).hexdigest()[:16]
    baseline = original_work(original_sql, hidden_databases)
    result = RoundResult(task_id=task_id,
                         duckdb_version=duckdb_version(),
                         config_hash=config_hash())
    standing_sql = None
    if standing_best and standing_best.get("sql"):
        if standing_best.get("task_id") in (None, "", task_id):
            standing_sql = standing_best["sql"]
    if standing_sql:
        ev_best = evaluate_rewrite(original_sql, standing_sql,
                                   hidden_databases, allowed_tables)
        if ev_best.valid:
            result.standing_best_rerun_work = ev_best.logical_work
            baseline = min(baseline, ev_best.logical_work)
    _ = standing_best_work  # legacy bare number: never a baseline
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

    # Winner selection runs AFTER Red breaks are known (below):
    # picking first would let a broken best rewrite block every
    # survivor. Broken Blues keep pre-payout provisional as break
    # stake; only unbroken Blues can win.
    broken: set[int] = set()
    broken_stake: dict[int, float] = {}
    bounty_events: list[dict] = []  # {red_uid, target_uid, nominal, receipt}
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
            # Stake floor: provisional 0 (below saving floor, standing
            # best not beaten) must not make a valid break worthless
            # or leave a funded bond unseized (live007). Slash and
            # nominal bounty both derive from stake; payable remains
            # capped at 0.8 x slash actually collected below.
            stake = break_stake(provisional.get(target.uid, 0.0))
            broken_stake[target.uid] = stake
            receipt["blue_provisional"] = provisional.get(target.uid, 0.0)
            receipt["break_stake"] = stake
            receipt["slash_nominal"] = SLASH_FACTOR * stake
            capped = bool(red.coldkey and earning_coldkeys.get(
                red.coldkey, red.uid) != red.uid)
            if capped:
                receipt["reason"] = "coldkey_cap_one_earning_hotkey"
            elif red.coldkey:
                earning_coldkeys[red.coldkey] = red.uid
            receipt["target_uid"] = target.uid
            # Nominal bounty is computed after winner selection
            # below, when total Blue provisional is final.
            bounty_events.append({"red_uid": red.uid,
                                  "target_uid": target.uid,
                                  "stake": stake,
                                  "capped": capped,
                                  "receipt": receipt})
        result.receipts.append(receipt)

    # Winner-take-all over UNBROKEN Blues only: canonical dedup
    # collapses exact clones, but cosmetic variants and work-padded
    # copies hash differently. Proportional sharing capped their
    # total yet let N copies crowd out the honest best rewrite's
    # share. Now the lowest-work survivor (earliest commit on a
    # tie) keeps its full provisional and every other survivor
    # earns exactly zero: copies cannot dilute, they must beat the
    # best work to earn. The second honest rewrite also earns zero
    # that round; that is the stated tradeoff. A broken neighbour
    # cannot win or dilute; its stake/slash stay at pre-payout
    # provisional (peer audit issue #1, finding 1).
    earning = [uid for uid, p in provisional.items()
               if p > 0 and uid not in broken]
    if len(earning) >= 2:
        commit_order = {b.uid: b.commit_order for b in blues}
        winner = min(earning,
                     key=lambda u: (blue_work[u], commit_order[u]))
        for uid in earning:
            if uid != winner:
                provisional[uid] = 0.0
        for receipt in result.receipts:
            if receipt.get("role") == "blue" \
                    and receipt.get("uid") in earning \
                    and "provisional_reward" in receipt:
                receipt["provisional_reward"] = provisional[
                    receipt["uid"]]
                receipt["winner_take_all"] = (
                    "best_unbroken_rewrite"
                    if receipt["uid"] == winner
                    else "not_best_unbroken_rewrite")

    # Nominal bounties now that provisional is final: winner at its
    # full provisional, other survivors zero, broken Blues at
    # pre-payout stake.
    total_blue = sum(provisional.values())
    for event in bounty_events:
        bounty = 0.0 if event["capped"] else scaled_red_bounty(
            event["stake"], total_blue)
        event["nominal"] = bounty
        receipt = event["receipt"]
        receipt["blue_provisional_total"] = total_blue
        receipt["bounty_scale"] = 1.0 / max(1.0, total_blue)
        receipt["bounty"] = bounty
        result.red_scores[event["red_uid"]] = (
            result.red_scores.get(event["red_uid"], 0.0) + bounty)

    for uid, reward in provisional.items():
        result.blue_scores[uid] = (
            -SLASH_FACTOR * broken_stake[uid]
            if uid in broken else reward)

    penalties = non_reveal_penalties or {}
    # Combined view kept for API compatibility; blue/red stay separate so
    # a same-UID Red bounty is never overwritten by Blue settlement.
    for uid in set(result.blue_scores) | set(result.red_scores) | set(penalties):
        result.scores[uid] = (result.blue_scores.get(uid, 0.0)
                              + result.red_scores.get(uid, 0.0)
                              + penalties.get(uid, 0.0))

    # Standing-best ratchet, per task: only unbroken surviving
    # rewrites, plus the previous standing SQL at its rerun work on
    # THIS round's databases. The stored entry carries the SQL so the
    # next round can rerun it instead of comparing stale numbers.
    blue_sql_by_uid = {b.uid: b.sql for b in blues}
    candidates = [(w, blue_sql_by_uid[uid])
                  for uid, w in blue_work.items() if uid not in broken]
    if standing_sql and result.standing_best_rerun_work is not None:
        candidates.append((result.standing_best_rerun_work, standing_sql))
    if candidates:
        # A wrong rewrite that survives one round must not poison the
        # baseline: when a screener is supplied (validator live mode
        # passes the reference Red engine; it is opt-in because a
        # full hunt costs ~20s), candidates are screened in work
        # order and any with a verified counterexample is evicted
        # from the ratchet, including the previous standing SQL.
        chosen = None
        for cand_work, cand_sql in sorted(candidates,
                                          key=lambda c: c[0]):
            if standing_screener is not None:
                found = standing_screener(
                    original_sql, cand_sql, list(ddl), allowed_tables)
                if found:
                    result.receipts.append({
                        "role": "standing_best_screen",
                        "reason": "counterexample_found_evicted",
                        "pattern": found.get("pattern"),
                        "work": cand_work})
                    continue
            chosen = (cand_work, cand_sql)
            break
        if chosen is not None:
            best_work, best_sql = chosen
            result.new_standing_best_work = best_work
            result.new_standing_best = {"task_id": task_id,
                                        "sql": best_sql,
                                        "work": best_work}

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
    # Metagraph map is authoritative for current UID ownership and
    # covers UIDs that submitted nothing this round.
    for uid, coldkey in (uid_coldkeys or {}).items():
        if coldkey:
            coldkey_of[int(uid)] = str(coldkey)
    for uid, coldkey in (non_reveal_penalty_coldkeys or {}).items():
        if coldkey:
            coldkey_of.setdefault(uid, coldkey)

    def ledger_key(uid: int) -> str:
        return f"ck:{coldkey_of[uid]}" if uid in coldkey_of else f"uid:{uid}"

    active_ledger = ledger if ledger is not None else RewardDebtLedger()
    # Bond balances before this round: release is computed on these,
    # never on money withheld this same round.
    pre_round_holdback = dict(active_ledger.holdback)

    # Pass 1: slashes and non-reveal penalties enter coldkey debt
    # FIRST, so a penalised/slashed coldkey cannot earn on another
    # hotkey (or another role) later in this same round. A slash is
    # collected first by seizing the target coldkey's holdback bond;
    # only the uncollected remainder becomes debt, and only collected
    # slash funds a bounty payable now (two-coldkey fix).
    for uid in sorted(result.blue_scores):
        if result.blue_scores[uid] < 0:
            slash = -result.blue_scores[uid]
            seized = active_ledger.seize_holdback(ledger_key(uid), slash)
            result.slash_collected[uid] = seized
            if slash - seized > 0:
                active_ledger.apply(
                    {ledger_key(uid): -(slash - seized)})
    for uid in sorted(penalties):
        if penalties[uid] < 0:
            active_ledger.apply({ledger_key(uid): penalties[uid]})

    # Bounty payable now, capped at 0.8 x slash actually collected
    # from the target; the unfunded remainder is escrowed and
    # released only against later real slash-debt repayment.
    payable_scores: dict[int, float] = {
        uid: 0.0 for uid in result.red_scores}
    for event in bounty_events:
        nominal = event["nominal"]
        collected = result.slash_collected.get(event["target_uid"], 0.0)
        payable = min(nominal,
                      BOUNTY_PER_COLLECTED_SLASH * collected)
        escrowed = nominal - payable
        payable_scores[event["red_uid"]] = (
            payable_scores.get(event["red_uid"], 0.0) + payable)
        result.bounty_payable[event["red_uid"]] = (
            result.bounty_payable.get(event["red_uid"], 0.0) + payable)
        result.bounty_escrowed[event["red_uid"]] = (
            result.bounty_escrowed.get(event["red_uid"], 0.0) + escrowed)
        if escrowed > 0:
            active_ledger.escrow_bounty(
                ledger_key(event["red_uid"]), event["red_uid"],
                ledger_key(event["target_uid"]), escrowed,
                red_coldkey=coldkey_of.get(event["red_uid"], ""))
        event["receipt"]["slash_collected"] = collected
        event["receipt"]["bounty_payable_now"] = payable
        event["receipt"]["bounty_escrowed"] = escrowed

    released_credits: dict[int, float] = {}

    def _escrow_payee(entry: dict) -> int | None:
        """Current UID of the coldkey that earned an escrow, or None.

        None keeps the escrow pending: the earning coldkey is not
        known to own any UID this round (absent Red with no
        metagraph entry, or UID reassigned and earner gone).
        Legacy entries with no recorded coldkey keep the old
        behaviour of crediting the recorded Red UID.
        """
        escrow_ck = entry.get("red_coldkey") or ""
        if not escrow_ck:
            return int(entry["red_uid"])
        if coldkey_of.get(int(entry["red_uid"])) == escrow_ck:
            return int(entry["red_uid"])
        owners = [uid for uid, ck in coldkey_of.items()
                  if ck == escrow_ck]
        return min(owners) if owners else None

    def credit_releases(released: list[dict]) -> list[tuple]:
        """Settle released escrow against each earner's own debt.

        Returns [(red_key, repaid)] for debt repaid by the credit:
        that repayment is itself real collection and can fund or
        release further escrow on that key. Payee was resolved
        before removal from escrow: the UID currently owned by the
        earning coldkey. Unknown/reassigned-away escrows stay
        pending in the ledger, never credited to a new UID owner
        and never silently destroyed (issue #1, finding 2).
        """
        repayments = []
        for rel in released:
            payee_uid = rel["payee_uid"]
            red_key = rel["red_key"]
            debt_before = active_ledger.debt.get(red_key, 0.0)
            adjusted = active_ledger.apply(
                {red_key: rel["amount"]})[red_key]
            released_credits[payee_uid] = (
                released_credits.get(payee_uid, 0.0) + adjusted)
            repaid_here = debt_before - active_ledger.debt.get(
                red_key, 0.0)
            if repaid_here > 0:
                repayments.append((red_key, repaid_here))
        return repayments

    def release_against_repayment(target_key: str, repaid: float):
        """Escrowed bounties on target_key, funded by real repayment.

        Repayment budget is reserved oldest first on the entries
        themselves, so funding survives rounds where the earner
        owns no known UID; known earners are paid their funded
        part now. Chained repayments shrink by
        BOUNTY_PER_COLLECTED_SLASH each hop (bounded loop).
        """
        queue = [(target_key, repaid)]
        for _ in range(16):
            if not queue:
                break
            key, amount = queue.pop(0)
            if amount <= 0:
                continue
            queue.extend(credit_releases(
                active_ledger.release_bounties(
                    key, amount, BOUNTY_PER_COLLECTED_SLASH,
                    resolve_payee=_escrow_payee)))

    def release_funded_escrow():
        """Auto-release escrow funded by earlier repayments.

        Runs every round after settlement: an earner who was
        absent when the target repaid (debt now possibly zero, so
        no repayment will ever trigger release again) is paid the
        reserved funded_amount in the first round their coldkey
        owns a known UID again, at that UID, with no new repayment
        required. Still-unknown earners stay pending, funded.
        """
        for _ in range(16):
            released = active_ledger.release_funded_bounties(
                resolve_payee=_escrow_payee)
            if not released:
                break
            for key, repaid in credit_releases(released):
                release_against_repayment(key, repaid)

    def settle_positive(scores: dict[int, float],
                        subs: list, withhold: bool = False
                        ) -> dict[int, float]:
        order = {s.uid: s.commit_order for s in subs}
        adjusted: dict[int, float] = {}
        for uid in sorted(scores, key=lambda u: (order.get(u, 0), u)):
            if scores[uid] > 0:
                key = ledger_key(uid)
                debt_before = active_ledger.debt.get(key, 0.0)
                remainder = active_ledger.apply({key: scores[uid]})[key]
                repaid = debt_before - active_ledger.debt.get(key, 0.0)
                if repaid > 0:
                    release_against_repayment(key, repaid)
                if withhold and remainder > 0:
                    # Fund the holdback bond from real earnings; the
                    # withheld part is not payable weight this round.
                    room = max(0.0, HOLDBACK_CAP
                               - active_ledger.holdback_balance(key))
                    withheld = min(HOLDBACK_FRACTION * remainder, room)
                    if withheld > 0:
                        active_ledger.withhold(key, withheld)
                        remainder -= withheld
                adjusted[uid] = remainder
            else:
                adjusted[uid] = 0.0
        return adjusted

    # Pass 2 Blue positives (holdback withheld), Pass 3 Red bounty
    # payable-now positives, exact earning UID. Escrow releases from
    # debt repayment in either pass credit adjusted_red.
    result.adjusted_blue = settle_positive(
        result.blue_scores, blues, withhold=True)
    # Bond release: a clean earning Blue gets back a fraction of its
    # pre-round bond as payable credit (settled against any debt
    # first). This gives the bond opportunity value, so breaking
    # your own rewrite forfeits future releases instead of
    # recovering dead money at 80 cents on the dollar.
    for blue in blues:
        if blue.uid in broken or provisional.get(blue.uid, 0.0) <= 0:
            continue
        key = ledger_key(blue.uid)
        pre_balance = pre_round_holdback.get(key, 0.0)
        if pre_balance <= 0:
            continue
        released = active_ledger.release_holdback(
            key, HOLDBACK_RELEASE_FRACTION * pre_balance)
        if released <= 0:
            continue
        debt_before = active_ledger.debt.get(key, 0.0)
        credit = active_ledger.apply({key: released})[key]
        repaid = debt_before - active_ledger.debt.get(key, 0.0)
        if repaid > 0:
            release_against_repayment(key, repaid)
        result.adjusted_blue[blue.uid] = (
            result.adjusted_blue.get(blue.uid, 0.0) + credit)
        result.receipts.append({
            "role": "holdback_release", "uid": blue.uid,
            "released": released, "credited": credit})
    result.adjusted_red = settle_positive(payable_scores, reds)
    # Funded escrow from earlier rounds auto-releases to earners
    # who own a known UID again, even with no repayment this round.
    release_funded_escrow()
    for uid, credit in released_credits.items():
        result.adjusted_red[uid] = (
            result.adjusted_red.get(uid, 0.0) + credit)
    result.adjusted_scores = {
        uid: result.adjusted_blue.get(uid, 0.0)
        + result.adjusted_red.get(uid, 0.0)
        for uid in set(result.adjusted_blue) | set(result.adjusted_red)
    }
    result.debt = active_ledger.to_dict()
    result.holdback = {str(k): v for k, v in sorted(
        active_ledger.holdback.items(), key=lambda kv: str(kv[0]))}
    result.pending_bounties = list(active_ledger.pending_bounties)

    # Capped weights with burn-UID sink on both mechanisms, built
    # strictly from the role-adjusted dicts. Empty rounds return
    # {0: 1.0}; a lone small bounty never captures the whole pool.
    result.weights = RewardDebtLedger.capped_weights(result.adjusted_scores)
    result.blue_weights = RewardDebtLedger.capped_weights(result.adjusted_blue)
    result.red_weights = RewardDebtLedger.capped_weights(result.adjusted_red)
    return result
