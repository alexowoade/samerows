"""Audit blockers (25 Dec 2026): two-coldkey self-farming, live006
status bug, DuckDB pin, per-task standing best, validator-permit
auth + bound reveal, seed/timeout/TABLESAMPLE."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.generator import generate_databases
from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (
    BlueSubmission, RedSubmission, config_hash, mechanism_config,
    score_round,
)
from samerows.receipt import make_receipt, verify_receipt
from samerows.red_engine import find_counterexample
from samerows.sandbox import (
    canonical_hash, check_counterexample, duckdb_pin_error,
    duckdb_version, evaluate_rewrite, pinned_duckdb_version,
    validate_sql,
)
from samerows.tasks import (
    ALLOWED_TABLES, BUGGY_REWRITE, BUGGY_STATUS_REWRITE,
    COUNTEREXAMPLE_ROWS, DDL, GOOD_REWRITE, HIDDEN_DATABASES,
    ORIGINAL_SQL,
)


def _round(blues, reds, **kw):
    return score_round(ORIGINAL_SQL, DDL, HIDDEN_DATABASES,
                       blues, reds, ALLOWED_TABLES, **kw)


# --- 1. two-coldkey self-farming ------------------------------------

def test_two_coldkey_self_farming_collects_nothing():
    ledger = RewardDebtLedger()
    total_paid = 0.0
    for i in range(4):
        r = _round(
            [BlueSubmission(2, BUGGY_REWRITE, 1, coldkey=f"fresh{i}")],
            [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                           COUNTEREXAMPLE_ROWS, 1,
                           coldkey="attacker_red")],
            ledger=ledger)
        assert r.red_scores[9] > 0            # nominal bounty
        assert r.bounty_payable[9] == 0.0     # funded by nothing
        assert r.adjusted_red[9] == 0.0
        assert 9 not in r.red_weights
        total_paid += r.adjusted_red[9]
    assert total_paid == 0.0
    # Slash debt sits on abandoned fresh coldkeys; escrow unpaid.
    assert len(ledger.debt) == 4
    assert len(ledger.pending_bounties) == 4


def test_established_blue_bounty_paid_from_seized_bond():
    ledger = RewardDebtLedger()
    earn = _round([BlueSubmission(1, GOOD_REWRITE, 1, coldkey="est")],
                  [], ledger=ledger)
    assert earn.holdback["ck:est"] > 0
    r = _round(
        [BlueSubmission(1, BUGGY_REWRITE, 1, coldkey="est")],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1, coldkey="honest_red")],
        ledger=ledger)
    assert r.slash_collected[1] > 0
    assert r.bounty_payable[9] == pytest.approx(
        min(r.red_scores[9], 0.8 * r.slash_collected[1]))
    assert r.adjusted_red[9] > 0
    assert r.red_weights[9] > 0


def test_escrowed_bounty_released_only_on_real_repayment():
    ledger = RewardDebtLedger()
    r = _round(
        [BlueSubmission(2, BUGGY_REWRITE, 1, coldkey="ckB")],
        [RedSubmission(9, canonical_hash(BUGGY_REWRITE),
                       COUNTEREXAMPLE_ROWS, 1, coldkey="ckR")],
        ledger=ledger)
    assert r.adjusted_red[9] == 0.0 and ledger.pending_bounties
    # Target coldkey earns honestly later: earnings repay slash debt,
    # releasing escrow at 0.8 x repaid, credited to the Red UID.
    # Validator supplies metagraph ownership: UID 9 still ckR, so
    # the absent Red's escrow releases to UID 9 (issue #1 fix).
    r2 = _round([BlueSubmission(2, GOOD_REWRITE, 1, coldkey="ckB")],
                [], ledger=ledger,
                uid_coldkeys={2: "ckB", 9: "ckR"})
    assert r2.adjusted_red[9] > 0
    assert r2.adjusted_red[9] <= 0.8 * abs(r.blue_scores[2]) + 1e-9


def test_holdback_and_escrow_persist(tmp_path):
    ledger = RewardDebtLedger(holdback={"ck:a": 0.3})
    ledger.escrow_bounty("ck:r", 9, "ck:a", 0.1)
    path = tmp_path / "ledger.json"
    ledger.save(path)
    loaded = RewardDebtLedger.load(path)
    assert loaded.holdback == {"ck:a": 0.3}
    assert loaded.pending_bounties[0]["amount"] == 0.1


# --- 2. live006 status bug -------------------------------------------

def test_live006_status_bug_passes_hidden_and_red_breaks_it():
    for seed in range(3):
        dbs = generate_databases(seed, count=3, ddl=DDL)
        ev = evaluate_rewrite(ORIGINAL_SQL, BUGGY_STATUS_REWRITE,
                              dbs, ALLOWED_TABLES)
        assert ev.valid, (seed, ev.reason)
    found = find_counterexample(ORIGINAL_SQL, BUGGY_STATUS_REWRITE,
                                DDL, ALLOWED_TABLES)
    assert found and found["rows_by_table"]


# --- 3. DuckDB pin ----------------------------------------------------

def test_duckdb_pin_check_and_receipt_fields(monkeypatch):
    assert duckdb_pin_error() is None  # test env runs the pin
    assert pinned_duckdb_version() == duckdb_version()
    monkeypatch.setenv("SAMEROWS_PINNED_DUCKDB_VERSION", "0.0.0-nope")
    assert "duckdb_version_mismatch" in duckdb_pin_error()
    ev = evaluate_rewrite(ORIGINAL_SQL, GOOD_REWRITE,
                          HIDDEN_DATABASES, ALLOWED_TABLES)
    assert not ev.valid and "duckdb_version_mismatch" in ev.reason
    monkeypatch.setenv("SAMEROWS_PINNED_DUCKDB_VERSION", duckdb_version())
    cfg = mechanism_config()
    assert cfg["duckdb_pinned"] == cfg["duckdb_installed"]
    assert config_hash()
    receipt = make_receipt(ORIGINAL_SQL, GOOD_REWRITE, [], 100, 50, True)
    assert receipt["duckdb_version"] == duckdb_version()
    assert receipt["config_hash"] == config_hash()
    assert verify_receipt(receipt)
    receipt["duckdb_version"] = "tampered"
    assert not verify_receipt(receipt)


# --- 4. standing best per task, rerun --------------------------------

def test_standing_best_rerun_on_current_databases():
    dbs_a = generate_databases(1, count=3, ddl=DDL)
    first = score_round(ORIGINAL_SQL, DDL, dbs_a,
                        [BlueSubmission(1, GOOD_REWRITE, 1)], [],
                        ALLOWED_TABLES, task_id="demo")
    best = first.new_standing_best
    assert best["task_id"] == "demo"
    # Different databases: baseline is the rerun work there, and
    # replaying the standing SQL earns zero on those databases.
    dbs_b = generate_databases(2, count=3, ddl=DDL)
    second = score_round(ORIGINAL_SQL, DDL, dbs_b,
                         [BlueSubmission(1, GOOD_REWRITE, 1)], [],
                         ALLOWED_TABLES, task_id="demo",
                         standing_best=best)
    ev = evaluate_rewrite(ORIGINAL_SQL, GOOD_REWRITE, dbs_b,
                          ALLOWED_TABLES)
    assert second.standing_best_rerun_work == ev.logical_work
    assert second.blue_scores[1] == 0.0
    # Wrong-task standing entry is ignored, never cross-compared.
    third = score_round(ORIGINAL_SQL, DDL, dbs_b,
                        [BlueSubmission(1, GOOD_REWRITE, 1)], [],
                        ALLOWED_TABLES, task_id="other-task",
                        standing_best=best)
    assert third.standing_best_rerun_work is None
    assert third.blue_scores[1] > 0


# --- 5. validator permit + bound reveal -------------------------------

def test_miner_auth_requires_validator_permit_and_binds_reveal():
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from neurons.auth import (
        HmacTestSigner, add_auth_middleware, sign_headers,
    )
    from neurons.miner import _commits, _requester_hotkey, _store_commit

    validator = HmacTestSigner(b"v-secret", "validator")
    attacker = HmacTestSigner(b"a-secret", "attacker")
    signers = {validator.hotkey: validator, attacker.hotkey: attacker}

    def verifier(hotkey, message, signature):
        signer = signers.get(hotkey)
        return bool(signer) and signer.verifier()(
            hotkey, message, signature)

    app = FastAPI()
    add_auth_middleware(app, verifier,
                        authorized_hotkeys={validator.hotkey})

    @app.post("/blue/commit")
    def commit(request: Request):
        return _store_commit("blue", 1, "r-auth",
                             {"rewrite_sql": "SELECT 1"},
                             _requester_hotkey(request))

    @app.post("/reveal")
    def reveal(request: Request):
        from neurons.miner import RevealTask, reveal as miner_reveal
        return miner_reveal(RevealTask(uid=1, round_id="r-auth",
                                       role="blue"), request)

    client = TestClient(app)
    body = b"{}"

    def post(path, signer):
        return client.post(path, content=body, headers={
            "content-type": "application/json",
            **sign_headers(signer, "POST", path, body)})

    # Valid signature, no validator permit: rejected.
    assert post("/blue/commit", attacker).status_code == 403
    assert post("/blue/commit", validator).status_code == 200
    # Attacker cannot reveal (403 at middleware), commit survives.
    assert post("/reveal", attacker).status_code == 403
    assert any(k.startswith("blue:r-auth:1:") for k in _commits)
    # Bound validator reveals fine.
    resp = post("/reveal", validator)
    assert resp.status_code == 200 and resp.json()["revealed"] is True


def test_reveal_bound_hotkey_mismatch_does_not_pop():
    from neurons.miner import RevealTask, _commits, _store_commit, reveal

    class FakeState:
        hotkey = "test:other"

    class FakeRequest:
        state = FakeState()

    _store_commit("blue", 7, "r-bind", {"rewrite_sql": "SELECT 1"},
                  "test:validator")
    out = reveal(RevealTask(uid=7, round_id="r-bind", role="blue"),
                 FakeRequest())
    assert out == {"revealed": False, "reason": "reveal_hotkey_mismatch"}
    assert any(k.startswith("blue:r-bind:7:") for k in _commits)
    _commits.pop("blue:r-bind:7", None)


# --- 6. seed / timeout / TABLESAMPLE ----------------------------------

def test_tablesample_rejected():
    for sql in ("SELECT * FROM customers TABLESAMPLE 10",
                "SELECT * FROM customers USING SAMPLE 10",
                "SELECT * FROM customers TABLESAMPLE BERNOULLI (10)"):
        ok, reason = validate_sql(sql, ALLOWED_TABLES)
        assert not ok and "TableSample" in reason, (sql, reason)


def test_candidate_timeout_after_retry_is_a_break(monkeypatch):
    import samerows.sandbox as sandbox

    real_run = sandbox.run_query
    calls = {"n": 0}

    def fake_run(setup, sql, timeout_s=2.0, rows_by_table=None,
                 allowed_tables=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return real_run(setup, sql, timeout_s,
                            rows_by_table=rows_by_table,
                            allowed_tables=allowed_tables)
        return {"error": "timeout"}

    monkeypatch.setattr(sandbox, "run_query", fake_run)
    is_break, reason = check_counterexample(
        ORIGINAL_SQL, BUGGY_REWRITE, list(DDL), ALLOWED_TABLES,
        rows_by_table=COUNTEREXAMPLE_ROWS)
    assert is_break and reason == "candidate_timeout_after_retry"


def test_live_round_refuses_placeholder_seed():
    import httpx

    from neurons.chain import ChainAdapter
    from neurons.validator_loop import MinerInfo, ValidatorLoop

    loop = ValidatorLoop(chain=ChainAdapter(), dry_run=False,
                         http_client=httpx.Client(
                             transport=httpx.MockTransport(
                                 lambda request: httpx.Response(
                                     200, json={"commit_hash": "x"})),
                             base_url="http://miner"))
    with pytest.raises(ValueError, match="placeholder"):
        loop.run_round(
            "live1", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
            [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckB")],
            [], block_hash="local-dry-run-live1",
            hidden_databases=HIDDEN_DATABASES)
