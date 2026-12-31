"""Layer 6 property tests (Hypothesis).

Bounded settings throughout: these properties guard invariants, they
are not a fuzzer campaign. Every property is deterministic in what it
asserts; Hypothesis only varies the inputs. One real score_round at
the end ties the abstract settlement properties back to SQL scoring,
duplicate canonical hashes and dummy-Red isolation.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hypothesis import given, settings
from hypothesis import strategies as st

from samerows.ledger import BURN_UID, RewardDebtLedger
from samerows.mechanism import (
    BOUNTY_FACTOR, MIN_SAVING_FLOOR, SLASH_FACTOR, BlueSubmission,
    RedSubmission, scaled_red_bounty, score_round, settle_provisional,
)
from samerows.sandbox import canonical_hash, validate_sql
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)

BOUNDED = settings(max_examples=60, deadline=None)
SMALL = settings(max_examples=40, deadline=None)

_ident = st.from_regex(r"[a-z][a-z0-9_]{0,11}", fullmatch=True).filter(
    lambda s: s not in ALLOWED_TABLES
    and s not in {"region", "status", "amount", "select", "from", "where"})


# --- validate_sql: never crashes, forbidden constructs rejected ---------

@given(st.text(max_size=300))
@BOUNDED
def test_validate_sql_never_crashes_on_arbitrary_text(sql):
    ok, reason = validate_sql(sql, ALLOWED_TABLES)
    assert isinstance(ok, bool)
    assert isinstance(reason, str) and reason


def _forbidden_sql(kind, ident, n, fn):
    templates = [
        # Non-deterministic / unapproved scalar functions.
        f"SELECT region, {fn}() FROM customers",
        f"SELECT {fn.upper()}() FROM customers WHERE id > {n}",
        # DDL / DML / admin roots.
        f"DROP TABLE {ident}",
        f"INSERT INTO customers VALUES ({n}, 'x')",
        f"UPDATE customers SET region = 'x' WHERE id = {n}",
        f"DELETE FROM customers WHERE id = {n}",
        f"CREATE TABLE {ident} (id INTEGER)",
        f"ALTER TABLE customers ADD COLUMN {ident} INTEGER",
        # Unknown tables, incl. schema-qualified and joined.
        f"SELECT * FROM {ident}",
        f"SELECT c.region FROM customers c JOIN {ident} x ON x.id = c.id",
        f"SELECT * FROM main.{ident}",
        # Table functions: file readers and generators.
        f"SELECT * FROM read_csv('{ident}.csv')",
        f"SELECT * FROM read_csv_auto('{ident}.csv')",
        f"SELECT * FROM read_parquet('{ident}.parquet')",
        f"SELECT * FROM read_json('{ident}.json')",
        f"SELECT * FROM range({n + 1})",
        f"SELECT * FROM generate_series(1, {n + 1})",
        # Stacked statements and LIMIT without ORDER BY.
        f"SELECT region FROM customers; DROP TABLE customers",
        f"SELECT region FROM customers LIMIT {n + 1}",
        f"SELECT * FROM (SELECT region FROM customers LIMIT {n + 1}) s",
    ]
    return templates[kind % len(templates)]


@given(kind=st.integers(min_value=0, max_value=10_000),
       ident=_ident,
       n=st.integers(min_value=0, max_value=10_000),
       fn=st.sampled_from(["random", "uuid", "now", "current_timestamp",
                           "getenv", "md5", "sha256", "epoch"]))
@BOUNDED
def test_validate_sql_rejects_forbidden_constructs(kind, ident, n, fn):
    sql = _forbidden_sql(kind, ident, n, fn)
    ok, reason = validate_sql(sql, ALLOWED_TABLES)
    assert not ok, (sql, reason)


# --- canonical_hash: alias rename + commutativity invariance ------------

_ALIAS_PAIRS = [("c", "o"), ("z", "a"), ("cust", "ord"), ("aa", "zz"),
                ("x1", "y2"), ("m", "n")]


@given(pair1=st.sampled_from(_ALIAS_PAIRS),
       pair2=st.sampled_from(_ALIAS_PAIRS),
       status=st.sampled_from(["paid", "open", "void"]),
       region=st.from_regex(r"[a-z]{1,8}", fullmatch=True),
       amount=st.integers(min_value=0, max_value=1000),
       out1=_ident, out2=_ident)
@BOUNDED
def test_canonical_hash_alias_and_commutativity_invariance(
        pair1, pair2, status, region, amount, out1, out2):
    a, b = pair1
    conds = [f"{b}.status = '{status}'", f"{a}.region <> '{region}'",
             f"{b}.amount > {amount}"]
    base = (f"SELECT {a}.region, SUM({b}.amount) AS {out1} "
            f"FROM customers {a} JOIN orders {b} "
            f"ON {b}.customer_id = {a}.id "
            f"WHERE {' AND '.join(conds)} GROUP BY {a}.region")
    a2, b2 = pair2
    conds2 = [f"{b2}.status = '{status}'", f"{a2}.region <> '{region}'",
              f"{b2}.amount > {amount}"]
    # Renamed aliases (possibly reverse-alphabetical), swapped equality
    # operands, reversed AND order, output-alias rename, AND 1=1.
    variant = (f"SELECT {a2}.region, SUM({b2}.amount) AS {out2} "
               f"FROM customers {a2} JOIN orders {b2} "
               f"ON {a2}.id = {b2}.customer_id "
               f"WHERE {' AND '.join(reversed(conds2))} AND 1 = 1 "
               f"GROUP BY {a2}.region")
    assert canonical_hash(base) == canonical_hash(variant)


# --- RewardDebtLedger invariants -----------------------------------------

@given(events=st.lists(
    st.tuples(st.sampled_from(["ck:a", "ck:b", "ck:c", "uid:7"]),
              st.floats(min_value=-1.0, max_value=1.0,
                        allow_nan=False, allow_infinity=False)),
    max_size=30))
@BOUNDED
def test_ledger_debt_and_adjusted_invariants(events):
    ledger = RewardDebtLedger()
    expected_debt = {}
    for key, score in events:
        adjusted = ledger.apply({key: score})[key]
        before = expected_debt.get(key, 0.0)
        if score < 0:
            expected_debt[key] = before - score
            assert adjusted == 0.0
        else:
            expected_debt[key] = max(0.0, before - score)
            assert adjusted == max(0.0, score - before)
        assert adjusted >= 0.0
        assert adjusted <= max(0.0, score)
        assert all(d >= 0.0 for d in ledger.debt.values())
        assert ledger.debt.get(key, 0.0) == expected_debt[key]


@given(scores=st.dictionaries(
    st.integers(min_value=0, max_value=12),
    st.floats(min_value=-1.0, max_value=2.0,
              allow_nan=False, allow_infinity=False),
    max_size=10))
@BOUNDED
def test_capped_weights_sum_to_one_including_burn(scores):
    weights = RewardDebtLedger.capped_weights(scores)
    assert weights
    assert all(w >= 0.0 for w in weights.values())
    assert math.isclose(sum(weights.values()), 1.0, abs_tol=1e-9)
    # No miner is ever normalized up past its raw positive score.
    for uid, weight in weights.items():
        if uid != BURN_UID:
            assert weight <= max(0.0, scores.get(uid, 0.0)) + 1e-12


def test_capped_weights_empty_and_all_zero_burn_everything():
    assert RewardDebtLedger.capped_weights({}) == {BURN_UID: 1.0}
    assert RewardDebtLedger.capped_weights({1: 0.0, 2: -0.5}) == {BURN_UID: 1.0}


# --- settle_provisional: one earner per coldkey and per digest -----------

@given(entries=st.lists(
    st.fixed_dictionaries({
        "quality": st.floats(min_value=0.0, max_value=1.0,
                             allow_nan=False, allow_infinity=False),
        "digest": st.sampled_from(["", "d1", "d2", "d3", "d4"]),
        "coldkey": st.sampled_from(["", "ck1", "ck2", "ck3"]),
    }), max_size=12))
@BOUNDED
def test_settle_provisional_single_earner_per_coldkey_and_digest(entries):
    full = [dict(entry, uid=i + 1, commit_order=i)
            for i, entry in enumerate(entries)]
    weights = settle_provisional(full)
    by_uid = {e["uid"]: e for e in full}
    earners = [uid for uid, w in weights.items() if w > 0]
    # At most one earning UID per digest and per non-empty coldkey.
    digests = [by_uid[uid]["digest"] for uid in earners]
    assert len(digests) == len(set(digests))
    coldkeys = [by_uid[uid]["coldkey"] for uid in earners
                if by_uid[uid]["coldkey"]]
    assert len(coldkeys) == len(set(coldkeys))
    for uid in earners:
        entry = by_uid[uid]
        assert entry["digest"]
        assert entry["quality"] >= MIN_SAVING_FLOOR
        # The earner is the earliest above-floor submission of its
        # digest: every later copy of that digest earns exactly zero.
        for other in full:
            if other["digest"] == entry["digest"] \
                    and other["commit_order"] > entry["commit_order"]:
                assert weights[other["uid"]] == 0.0
    for entry in full:
        if not entry["digest"] or entry["quality"] < MIN_SAVING_FLOOR:
            assert weights[entry["uid"]] == 0.0
    # Capped, never normalized up: total weight <= 1.
    assert sum(weights.values()) <= 1.0 + 1e-9
    assert all(w >= 0.0 for w in weights.values())


# --- Self-attack is negative in normalized emission terms ----------------

@given(reward=st.floats(min_value=0.051, max_value=1.0,
                        allow_nan=False, allow_infinity=False),
       total_blue=st.floats(min_value=0.0, max_value=10.0,
                            allow_nan=False, allow_infinity=False))
@BOUNDED
def test_self_attack_negative_at_50_50_for_every_crowding(reward, total_blue):
    bounty = scaled_red_bounty(reward, total_blue)
    assert bounty == BOUNTY_FACTOR * reward / max(1.0, total_blue)
    # 50/50 mechanism split. Red emission share is half the (already
    # crowding-scaled) bounty weight; the Blue slash share is half the
    # slash over the same max(1, S_B) Blue-pool denominator.
    red_emission = 0.5 * bounty
    blue_slash_share = 0.5 * SLASH_FACTOR * reward / max(1.0, total_blue)
    assert red_emission - blue_slash_share < 0
    assert math.isclose(red_emission / blue_slash_share,
                        BOUNTY_FACTOR / SLASH_FACTOR)


@given(qualities=st.lists(
    st.floats(min_value=MIN_SAVING_FLOOR, max_value=1.0,
              allow_nan=False, allow_infinity=False),
    min_size=1, max_size=8))
@SMALL
def test_crowded_settlement_bounty_still_loses(qualities):
    # Distinct digests/coldkeys, winner-take-all: only the best
    # quality earns (earliest commit on a tie), so crowding cannot
    # dilute the winner and S_B is the winner alone, never the sum.
    entries = [{"uid": i + 1, "quality": q, "digest": f"d{i}",
                "commit_order": i, "coldkey": f"ck{i}"}
               for i, q in enumerate(qualities)]
    weights = settle_provisional(entries)
    total_blue = max(qualities)
    assert math.isclose(sum(weights.values()),
                        total_blue / max(1.0, total_blue))
    earners = [uid for uid, w in weights.items() if w > 0]
    assert len(earners) == 1
    for q in qualities:
        net = 0.5 * scaled_red_bounty(q, total_blue) \
            - 0.5 * SLASH_FACTOR * q / max(1.0, total_blue)
        assert net < 0


# --- One real score_round: duplicate hash, dummy Red, self-attack --------

def test_score_round_duplicate_dummy_red_and_self_attack():
    alias_clone = GOOD_REWRITE.replace("customers c", "customers z") \
        .replace("c.region", "z.region").replace("c.id", "z.id")
    assert canonical_hash(alias_clone) == canonical_hash(GOOD_REWRITE)
    blues = [
        BlueSubmission(uid=1, sql=GOOD_REWRITE, commit_order=1, coldkey="ckA"),
        BlueSubmission(uid=2, sql=alias_clone, commit_order=2, coldkey="ckB"),
        BlueSubmission(uid=3, sql=BUGGY_REWRITE, commit_order=3, coldkey="ckC"),
    ]
    reds = [
        # Dummy Red from the earning Blue's UID/coldkey: must not leak
        # the Blue score into mechid 1.
        RedSubmission(uid=1, target_canonical_hash="missing",
                      rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=1,
                      coldkey="ckA"),
        # Self-attack: UID 3 breaks its own buggy Blue.
        RedSubmission(uid=3, target_canonical_hash=canonical_hash(BUGGY_REWRITE),
                      rows_by_table=COUNTEREXAMPLE_ROWS, commit_order=2,
                      coldkey="ckC"),
    ]
    r = score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues, reds,
                    ALLOWED_TABLES)
    # Later duplicate canonical hash earns exactly zero.
    assert r.blue_scores[2] == 0.0
    assert any(rec.get("uid") == 2
               and rec.get("reason") == "duplicate_canonical_hash"
               for rec in r.receipts)
    # No cross-mechanism leakage from the dummy Red.
    assert r.adjusted_blue[1] > 0
    assert r.adjusted_red[1] == 0.0
    assert 1 not in r.red_weights
    # Self-attack: slash debt first, bounty only repays part of it.
    provisional = {rec["uid"]: rec["provisional_reward"]
                   for rec in r.receipts
                   if rec.get("role") == "blue"
                   and "provisional_reward" in rec}
    total_blue = sum(provisional.values())
    reward = provisional[3]
    assert r.blue_scores[3] == -SLASH_FACTOR * reward
    assert r.red_scores[3] == scaled_red_bounty(reward, total_blue)
    net_emission = 0.5 * r.red_scores[3] \
        - 0.5 * SLASH_FACTOR * reward / max(1.0, total_blue)
    assert net_emission < 0
    assert r.adjusted_red[3] == 0.0
    assert r.debt["ck:ckC"] > 0
    assert math.isclose(sum(r.blue_weights.values()), 1.0)
    assert math.isclose(sum(r.red_weights.values()), 1.0)
