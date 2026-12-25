"""Regression tests: audit Section 1 fixes + Layer 5.

Exploits covered:
- dummy Red submission leaking Blue score into mechid 1
- shared coldkey paying lowest UID instead of earning UID
- canonical hash reverse-alphabetical alias clone
- union_all_branch_merge same-literal and projected-literal mismatch
- correlated decorrelation COUNT DISTINCT + predicate, multi-alias
- worker rlimits (no NPROC, FSIZE 0, CPU cap)
Layer 5: btauth/1 headers/replay/middleware, ChainAdapter signing,
validator loop end-to-end with fake miners, smoke offline shape.
"""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neurons.auth import (
    AuthError, HmacTestSigner, ReplayCache, add_auth_middleware,
    sign_headers, verify_headers,
)
from neurons.chain import ChainAdapter
from neurons.validator_loop import MinerInfo, ValidatorLoop, derive_seed
from samerows.mechanism import BlueSubmission, RedSubmission, score_round
from samerows.sandbox import canonical_hash
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, COUNTEREXAMPLE_ROWS, DDL,
    GOOD_REWRITE, HIDDEN_DATABASES, ORIGINAL_SQL,
)
from samerows.transforms import candidates, rewrite


def _round(blues, reds):
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues, reds,
                       ALLOWED_TABLES)


# --- Section 1: cross-mechanism leakage -------------------------------

def test_dummy_red_submission_does_not_leak_blue_score_to_mechid1():
    blues = [BlueSubmission(uid=1, sql=GOOD_REWRITE, commit_order=1,
                            coldkey="ckA")]
    reds = [RedSubmission(uid=1, target_canonical_hash="missing",
                          rows_by_table=COUNTEREXAMPLE_ROWS,
                          commit_order=1, coldkey="ckA")]
    r = _round(blues, reds)
    assert r.blue_scores[1] > 0
    assert r.red_scores[1] == 0.0
    assert r.adjusted_blue[1] > 0
    assert r.adjusted_red[1] == 0.0
    assert r.blue_weights.get(1, 0) > 0
    # The exploit paid UID 1 ~40% of mechid 1; now burn takes all.
    assert r.red_weights == {0: 1.0}


def test_shared_coldkey_pays_earning_uid_not_lowest():
    blues = [BlueSubmission(uid=5, sql=GOOD_REWRITE, commit_order=1,
                            coldkey="ckA")]
    reds = [RedSubmission(uid=2, target_canonical_hash="missing",
                          rows_by_table=COUNTEREXAMPLE_ROWS,
                          commit_order=1, coldkey="ckA")]
    r = _round(blues, reds)
    assert r.adjusted_blue[5] > 0
    assert r.adjusted_red[2] == 0.0
    assert r.blue_weights.get(5, 0) > 0
    assert 2 not in r.blue_weights
    assert r.red_weights == {0: 1.0}


def test_blue_slash_debt_repays_before_red_bounty_same_coldkey():
    # Pre-existing coldkey debt: Red bounty first repays it, exact UID.
    from samerows.ledger import RewardDebtLedger
    # Target Blue bond funded, so bounty is payable from collected
    # slash and then repays Red coldkey's pre-existing debt.
    ledger = RewardDebtLedger(debt={"ck:ckR": 0.05},
                              holdback={"ck:ckB": 0.5})
    blues = [BlueSubmission(uid=2, sql=BUGGY_REWRITE, commit_order=1,
                            coldkey="ckB")]
    reds = [RedSubmission(uid=9,
                          target_canonical_hash=canonical_hash(BUGGY_REWRITE),
                          rows_by_table=COUNTEREXAMPLE_ROWS,
                          commit_order=1, coldkey="ckR")]
    r = score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES, blues, reds,
                    ALLOWED_TABLES, ledger=ledger)
    assert r.red_scores[9] > 0.05
    assert abs(r.adjusted_red[9] - (r.red_scores[9] - 0.05)) < 1e-9
    assert r.red_weights.get(9, 0) > 0
    assert 9 not in r.blue_weights


# --- Section 1: canonical hash alias bypass ---------------------------

def test_canonical_hash_reverse_alphabetical_alias_clone():
    a = ("SELECT a.region FROM customers a JOIN orders b "
         "ON a.id = b.customer_id")
    b = ("SELECT z.region FROM customers z JOIN orders a "
         "ON z.id = a.customer_id")
    assert canonical_hash(a) == canonical_hash(b)


# --- Section 1: union merge soundness ---------------------------------

_UNION = (
    "SELECT c.region, '{p1}' AS status, SUM(o.amount) AS t "
    "FROM customers c JOIN orders o ON o.customer_id = c.id "
    "WHERE o.status = '{f1}' GROUP BY c.region UNION ALL "
    "SELECT c.region, '{p2}', SUM(o.amount) "
    "FROM customers c JOIN orders o ON o.customer_id = c.id "
    "WHERE o.status = '{f2}' GROUP BY c.region")


def _union_transforms(sql):
    return [c["transforms"] for c in candidates(sql)
            if "union_all_branch_merge" in c["transforms"]]


def test_union_merge_same_literal_does_not_fire():
    sql = _UNION.format(p1="paid", f1="paid", p2="paid", f2="paid")
    assert _union_transforms(sql) == []


def test_union_merge_projected_literal_mismatch_does_not_fire():
    sql = _UNION.format(p1="tier_a", f1="paid", p2="open", f2="open")
    assert _union_transforms(sql) == []


def test_union_merge_valid_still_fires():
    sql = _UNION.format(p1="paid", f1="paid", p2="open", f2="open")
    assert _union_transforms(sql)


# --- Section 1: correlated decorrelation edges ------------------------

def test_count_distinct_with_extra_predicate_skips_safely():
    sql = ("SELECT c.region, (SELECT COUNT(DISTINCT o.status) "
           "FROM orders o WHERE o.customer_id = c.id AND o.amount > 0) "
           "AS n FROM customers c")
    result = rewrite(sql)
    assert "THEN DISTINCT" not in result["rewrite_sql"]
    assert not result["transform_applied"]


def test_multiple_subqueries_different_child_aliases():
    sql = ("SELECT c.region, "
           "(SELECT SUM(o1.amount) FROM orders o1 "
           " WHERE o1.customer_id = c.id) AS s, "
           "(SELECT COUNT(*) FROM orders o2 "
           " WHERE o2.customer_id = c.id AND o2.status = 'paid') AS n "
           "FROM customers c")
    result = rewrite(sql)
    assert result["transform_applied"]
    assert "o2." not in result["rewrite_sql"]
    # And it is actually equivalent on the hidden database.
    from samerows.sandbox import evaluate_rewrite
    ev = evaluate_rewrite(sql, result["rewrite_sql"],
                          HIDDEN_DATABASES, ALLOWED_TABLES)
    assert ev.valid, ev.reason


# --- Section 1: worker rlimits -----------------------------------------

def test_worker_rlimits_no_nproc():
    import inspect

    from samerows import worker
    source = inspect.getsource(worker._apply_rlimits)
    assert "RLIMIT_NPROC" not in source.split('"""')[2]  # code, not doc
    assert "RLIMIT_FSIZE" in source
    assert "RLIMIT_CPU" in source


# --- Layer 5: auth ------------------------------------------------------

def test_btauth_headers_round_trip_and_replay():
    signer = HmacTestSigner(b"secret", "miner1")
    headers = sign_headers(signer, "POST", "/blue/commit", b"{}",
                           timestamp_ns=1_000_000_000_000, nonce="abc")
    cache = ReplayCache()
    hotkey = verify_headers(headers, "POST", "/blue/commit", b"{}",
                            signer.verifier(),
                            now_ns=1_000_000_000_000, replay_cache=cache)
    assert hotkey == "test:miner1"
    with pytest.raises(AuthError, match="replayed_nonce"):
        verify_headers(headers, "POST", "/blue/commit", b"{}",
                       signer.verifier(), now_ns=1_000_000_000_000,
                       replay_cache=cache)


def test_btauth_rejects_tampered_body_and_stale_timestamp():
    signer = HmacTestSigner(b"secret")
    headers = sign_headers(signer, "POST", "/x", b"body",
                           timestamp_ns=1_000_000_000_000, nonce="n1")
    with pytest.raises(AuthError, match="bad_signature"):
        verify_headers(headers, "POST", "/x", b"tampered",
                       signer.verifier(), now_ns=1_000_000_000_000)
    with pytest.raises(AuthError, match="timestamp_outside"):
        verify_headers(headers, "POST", "/x", b"body",
                       signer.verifier(),
                       now_ns=1_000_000_000_000 + 61_000_000_000)


def test_auth_middleware_protects_routes():
    signer = HmacTestSigner(b"secret", "validator")
    app = FastAPI()
    add_auth_middleware(app, signer.verifier())

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/work")
    def work():
        return {"ok": True}

    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/health").status_code == 200
    assert client.post("/work", content=b"{}").status_code == 401
    headers = sign_headers(signer, "POST", "/work", b"{}")
    assert client.post("/work", content=b"{}",
                       headers=headers).status_code == 200


def test_chain_adapter_sign_request_with_injected_signer():
    signer = HmacTestSigner(b"secret", "validator")
    adapter = ChainAdapter(signer=signer)
    signature = adapter.sign_request(b"payload")
    assert signer.verifier()(signer.hotkey, b"payload", signature)
    headers = adapter.signed_headers("POST", "/blue/commit", b"{}")
    assert headers["x-samerows-hotkey"] == signer.hotkey
    assert adapter.netuid == 746


def test_sr25519_generated_keypair_when_available():
    try:
        from neurons.auth import KeypairSigner, generate_keypair, \
            sr25519_verifier
        signer = KeypairSigner(generate_keypair())
    except RuntimeError:
        pytest.skip("substrate-interface not installed (chain extra)")
    headers = sign_headers(signer, "POST", "/x", b"body")
    assert verify_headers(headers, "POST", "/x", b"body",
                          sr25519_verifier) == signer.hotkey


# --- Layer 5: validator loop -------------------------------------------

def _fake_miner_transport(blue_sql):
    """httpx transport implementing miner commit/reveal for one Blue
    (uid 1, submits blue_sql) and one Red (uid 2, breaks it)."""
    from samerows.sandbox import commit_hash
    store = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        path = request.url.path
        if path == "/blue/commit":
            body = {"rewrite_sql": blue_sql}
        elif path == "/red/commit":
            body = {"target_canonical_hash":
                    payload["target_canonical_hash"],
                    "rows_by_table": COUNTEREXAMPLE_ROWS}
        elif path == "/reveal":
            entry = store.pop(
                f"{payload['role']}:{payload['round_id']}:{payload['uid']}")
            return httpx.Response(200, json={
                "revealed": True, "salt": entry[0], "payload": entry[1]})
        else:
            return httpx.Response(404, json={})
        text = json.dumps(body, sort_keys=True)
        salt = "testsalt"
        store[f"{path.split('/')[1]}:{payload['round_id']}:"
              f"{payload['uid']}"] = (salt, text)
        return httpx.Response(200, json={
            "commit_hash": commit_hash(payload["uid"], salt, text),
            "uid": payload["uid"], "found": True})

    return httpx.MockTransport(handler)


def test_validator_loop_end_to_end_burn_and_receipt_chain(tmp_path):
    signer = HmacTestSigner(b"secret", "validator")
    client = httpx.Client(transport=_fake_miner_transport(BUGGY_REWRITE),
                          base_url="http://miner")
    loop = ValidatorLoop(
        chain=ChainAdapter(signer=signer), dry_run=True, signer=signer,
        ledger_path=tmp_path / "ledger.json",
        receipts_dir=tmp_path / "receipts",
        state_path=tmp_path / "state.json", http_client=client)
    receipt = loop.run_round(
        "r1", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
        [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckB")],
        [MinerInfo(uid=2, endpoint="http://miner", coldkey="ckR")],
        block_hash="0xabc123", hidden_databases=HIDDEN_DATABASES)
    assert receipt["seed"] == derive_seed("0xabc123", "r1")
    assert receipt["blue_scores"]["1"] < 0          # buggy, slashed
    assert receipt["red_scores"]["2"] > 0           # nominal bounty
    assert receipt["blue_weights_mechid_0"] == {"0": 1.0}
    # Fresh Blue coldkey, no holdback bond: bounty escrowed, not
    # payable, mechid 1 burns (two-coldkey self-farming fix).
    assert receipt["bounty_payable"]["2"] == 0.0
    assert receipt["bounty_escrowed"]["2"] > 0
    assert receipt["red_weights_mechid_1"] == {"0": 1.0}
    assert receipt["duckdb_version"] and receipt["config_hash"]
    assert receipt["weight_outcomes"]["0"]["dry_run"] is True
    assert receipt["weight_outcomes"]["1"]["mechid"] == 1
    assert receipt["signature"] and receipt["receipt_hash"]
    assert (tmp_path / "receipts" / "round_r1.json").exists()
    assert (tmp_path / "ledger.json").exists()

    # Second round chains to the first receipt hash.
    client2 = httpx.Client(transport=_fake_miner_transport(GOOD_REWRITE),
                           base_url="http://miner")
    loop.http_client = client2
    loop._client = client2
    receipt2 = loop.run_round(
        "r2", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
        [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckB")],
        [MinerInfo(uid=2, endpoint="http://miner", coldkey="ckR")],
        block_hash="0xdef456", hidden_databases=HIDDEN_DATABASES)
    assert receipt2["prev_receipt_hash"] == receipt["receipt_hash"]
    assert receipt2["blue_scores"]["1"] > 0


def test_smoke_test_offline_shape():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "smoke_test", Path(__file__).parents[1] / "scripts/smoke_test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.smoke(746, "test")
    assert report["netuid"] == 746
    assert report["status"] in ("live", "offline")
    if report["status"] == "offline":
        assert report["reason"]


def test_non_reveal_penalty_debt_blocks_same_round_earnings():
    # UID 7 (coldkey ckA) committed and never revealed: penalty enters
    # ckA debt in pass 1, so UID 5's same-round Blue earning on the
    # same coldkey first repays it instead of being paid in full.
    penalty = -0.10
    clean = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(5, GOOD_REWRITE, 1, coldkey="ckA")], [],
        ALLOWED_TABLES)
    penalised = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(5, GOOD_REWRITE, 1, coldkey="ckA")], [],
        ALLOWED_TABLES,
        non_reveal_penalties={7: penalty},
        non_reveal_penalty_coldkeys={7: "ckA"})
    assert clean.adjusted_blue[5] > 0
    # Penalty repays first; holdback withholds half the remainder in
    # both rounds, so the adjusted difference is half the penalty.
    assert penalised.adjusted_blue[5] == pytest.approx(
        clean.adjusted_blue[5] + penalty / 2)
    assert penalised.scores[7] == penalty
    assert 7 not in penalised.blue_weights
    # A penalty larger than the earning leaves residual coldkey debt
    # and pays the earning UID nothing this round.
    wiped = score_round(
        ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
        [BlueSubmission(5, GOOD_REWRITE, 1, coldkey="ckA")], [],
        ALLOWED_TABLES,
        non_reveal_penalties={7: -10.0},
        non_reveal_penalty_coldkeys={7: "ckA"})
    assert wiped.adjusted_blue[5] == 0.0
    assert wiped.blue_weights == {0: 1.0}
    assert wiped.debt["ck:ckA"] > 0
