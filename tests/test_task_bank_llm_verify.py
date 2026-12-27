"""Items 3+4: task bank rotation, LLM miner gating, receipt
verification CLI/library, and two-validator consensus.

LLM proposals are untrusted: they win only through the same sandbox
evaluation as rule candidates plus a Red self-check. Receipt
re-execution is honest about missing inputs (not_reexecutable) and
DuckDB-version dependence.
"""
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import neurons.miner as miner
from neurons.auth import HmacTestSigner
from neurons.chain import ChainAdapter
from neurons.miner import BlueTask, blue_search, llm_candidates, \
    set_llm_provider
from neurons.validator_loop import MinerInfo, ValidatorLoop
from neurons.validator_loop import derive_seed as loop_derive_seed
from samerows.receipt_verify import derive_seed, recompute_receipt_hash, \
    verify_round_receipt
from samerows.sandbox import commit_hash, evaluate_rewrite, original_work
from samerows.task_bank import TASK_NAMES, rotate_task, task_for_schema
from samerows.tasks import (ALLOWED_TABLES, BUGGY_REWRITE,
                            COUNTEREXAMPLE_ROWS, DDL, GOOD_REWRITE,
                            HIDDEN_DATABASES, ORIGINAL_SQL)
from samerows.transforms import candidates

ROOT = Path(__file__).resolve().parents[1]
DEMO_TASK = BlueTask(original_sql=ORIGINAL_SQL, ddl=DDL,
                     allowed_tables=sorted(ALLOWED_TABLES))


# --- 3a. Task bank -----------------------------------------------------

def test_rotate_task_deterministic_and_covers_all_schemas():
    assert rotate_task(42) == rotate_task(42)
    assert rotate_task(42).original_sql == rotate_task(42).original_sql
    names = {rotate_task(seed).name for seed in range(30)}
    assert names == set(TASK_NAMES)
    for name in TASK_NAMES:
        assert task_for_schema(name, 7) == task_for_schema(name, 7)
    with pytest.raises(ValueError):
        task_for_schema("nope", 1)


def test_identifier_and_constant_randomization_per_seed():
    for name in TASK_NAMES:
        a, b = task_for_schema(name, 7), task_for_schema(name, 8)
        # Identifiers differ per seed and never reuse demo tables.
        assert a.allowed_tables != b.allowed_tables
        assert not (a.allowed_tables & {"customers", "orders"})
        # Renamed consistently: every allowed table is in DDL and SQL,
        # canonical table names are gone.
        ddl_text = " ".join(a.ddl)
        for table in a.allowed_tables:
            assert table in ddl_text and table in a.original_sql
        for canonical in a.identifier_map:
            assert not re.search(rf"\b{canonical}\b", ddl_text)
            assert not re.search(rf"\b{canonical}\b", a.original_sql)
        # Predicate state constant is in the SQL.
        assert f"'{a.constants['state']}'" in a.original_sql
    # Constants actually vary across seeds (state + numeric threshold).
    states = {task_for_schema("inventory_depot", s).constants["state"]
              for s in range(20)}
    thresholds = {task_for_schema("inventory_depot", s)
                  .constants["threshold"] for s in range(20)}
    assert len(states) > 1 and len(thresholds) > 1


def test_hidden_databases_deterministic():
    task = task_for_schema("saas_billing", 3)
    assert task.hidden_databases(data_seed=99) == \
        task.hidden_databases(data_seed=99)
    assert task.hidden_databases(data_seed=99) != \
        task.hidden_databases(data_seed=100)
    databases = task.hidden_databases(data_seed=99)
    assert databases[0] == list(task.ddl)          # empty tables first
    assert len(databases) == 3


@pytest.mark.parametrize("name", TASK_NAMES)
def test_task_original_executes_and_transform_improves(name):
    task = task_for_schema(name, 7)
    databases = task.hidden_databases()
    baseline = original_work(task.original_sql, databases)
    assert baseline > 0
    cands = candidates(task.original_sql, list(task.ddl))
    assert cands, f"no rule candidate for {name}"
    best = min(
        (evaluate_rewrite(task.original_sql, c["rewrite_sql"],
                          databases, set(task.allowed_tables))
         for c in cands),
        key=lambda ev: ev.logical_work if ev.valid else 1 << 62)
    assert best.valid, best.reason
    assert best.logical_work < baseline


# --- 3b. LLM miner -----------------------------------------------------

@pytest.fixture
def llm_clean(monkeypatch):
    for var in ("SAMEROWS_LLM_MINER", "SAMEROWS_LLM_PROVIDER",
                "SAMEROWS_LLM_API_URL", "SAMEROWS_LLM_API_KEY",
                "SAMEROWS_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    previous = set_llm_provider(None)
    yield monkeypatch
    set_llm_provider(previous)


def test_llm_off_by_default_mock_opt_in(llm_clean):
    assert llm_candidates(DEMO_TASK) == []
    llm_clean.setenv("SAMEROWS_LLM_MINER", "1")
    # Enabled but no provider configured: still nothing, no crash.
    assert llm_candidates(DEMO_TASK) == []
    llm_clean.setenv("SAMEROWS_LLM_PROVIDER", "mock")
    proposals = llm_candidates(DEMO_TASK)
    assert len(proposals) == 1
    assert proposals[0]["transforms"] == ["llm_proposal"]
    assert proposals[0]["rewrite_sql"] != ORIGINAL_SQL.strip()


def test_llm_provider_injection_normalization_and_failure(llm_clean):
    def provider(task):
        return ["```sql\nSELECT 1\n```", "SELECT 1", "",
                {"rewrite_sql": "SELECT 2;"}]

    proposals = llm_candidates(DEMO_TASK, provider=provider)
    assert [p["rewrite_sql"] for p in proposals] == ["SELECT 1",
                                                     "SELECT 2"]
    assert all(p["transforms"] == ["llm_proposal"] for p in proposals)

    def boom(task):
        raise RuntimeError("provider down")

    assert llm_candidates(DEMO_TASK, provider=boom) == []


def test_llm_http_provider_only_with_env_and_key_not_leaked(llm_clean):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, headers=headers, json=json)
        return types.SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {
                "content": "```sql\nSELECT 1\n```"}}]})

    llm_clean.setattr(httpx, "post", fake_post)
    llm_clean.setenv("SAMEROWS_LLM_MINER", "1")
    llm_clean.setenv("SAMEROWS_LLM_API_URL",
                     "http://127.0.0.1:9/v1/chat/completions")
    llm_clean.setenv("SAMEROWS_LLM_API_KEY", "test-key-not-real")
    proposals = llm_candidates(DEMO_TASK)
    assert proposals == [{"rewrite_sql": "SELECT 1",
                          "transforms": ["llm_proposal"]}]
    assert captured["headers"]["Authorization"] == \
        "Bearer test-key-not-real"
    assert "test-key-not-real" not in json.dumps(proposals)
    assert "test-key-not-real" not in json.dumps(captured["json"])


def test_llm_proposal_wins_only_after_sandbox_and_red_check(
        llm_clean, monkeypatch):
    # Rule candidates disabled so the win is attributable to the LLM.
    monkeypatch.setattr(miner, "candidates", lambda sql, ddl=None: [])
    set_llm_provider(lambda task: [GOOD_REWRITE])
    result = blue_search(DEMO_TASK)
    assert result["transform_applied"]
    assert result["transforms"] == ["llm_proposal"]
    assert result["logical_work"] < result["baseline_work"]
    entry = result["candidates_evaluated"][0]
    assert entry["valid"] and entry["red_self_check"] == "passed"


def test_bad_llm_proposal_rejected_by_sandbox(llm_clean, monkeypatch):
    monkeypatch.setattr(miner, "candidates", lambda sql, ddl=None: [])
    # Inner-join rewrite drops customers with no orders: edge
    # databases expose it, so it must never win.
    set_llm_provider(lambda task: [BUGGY_REWRITE])
    result = blue_search(DEMO_TASK)
    assert not result["transform_applied"]
    assert result["rewrite_sql"] == ORIGINAL_SQL
    entry = result["candidates_evaluated"][0]
    assert entry["transforms"] == ["llm_proposal"]
    assert not entry["valid"]


def test_llm_proposal_rejected_by_red_self_check(llm_clean, monkeypatch):
    monkeypatch.setattr(miner, "candidates", lambda sql, ddl=None: [])
    monkeypatch.setattr(
        miner, "find_counterexample",
        lambda *a, **k: {"rows_by_table": COUNTEREXAMPLE_ROWS,
                         "pattern": "fake_break", "verified": True})
    set_llm_provider(lambda task: [GOOD_REWRITE])
    result = blue_search(DEMO_TASK)
    assert not result["transform_applied"]
    entry = result["candidates_evaluated"][0]
    assert entry["reason"] == "red_self_check_break"
    assert entry["red_self_check"] == "break:fake_break"


# --- 4. Receipt verification + consensus -------------------------------

def _fake_transport(blue_sql, red_breaks=True):
    store = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        path = request.url.path
        if path == "/reveal":
            salt, text = store.pop(
                f"{payload['role']}:{payload['round_id']}:{payload['uid']}")
            return httpx.Response(200, json={
                "revealed": True, "salt": salt, "payload": text})
        if path == "/blue/commit":
            body, role = {"rewrite_sql": blue_sql}, "blue"
        elif path == "/red/commit" and red_breaks:
            body, role = {"target_canonical_hash":
                          payload["target_canonical_hash"],
                          "rows_by_table": COUNTEREXAMPLE_ROWS}, "red"
        else:
            return httpx.Response(200, json={"found": False,
                                             "commit_hash": None})
        text = json.dumps(body, sort_keys=True)
        store[f"{role}:{payload['round_id']}:{payload['uid']}"] = \
            ("testsalt", text)
        return httpx.Response(200, json={
            "commit_hash": commit_hash(payload["uid"], "testsalt", text),
            "uid": payload["uid"], "found": True})

    return httpx.MockTransport(handler)


def _make_loop(tmp_path, name, transport, signer=None):
    return ValidatorLoop(
        chain=ChainAdapter(signer=signer), dry_run=True, signer=signer,
        ledger_path=tmp_path / f"{name}_ledger.json",
        receipts_dir=tmp_path / f"{name}_receipts",
        state_path=tmp_path / f"{name}_state.json",
        http_client=httpx.Client(transport=transport,
                                 base_url="http://miner"))


@pytest.fixture(scope="module")
def generated_receipts(tmp_path_factory):
    """Two chained rounds; hidden DBs derived from the receipt seed
    (no override) so demo re-execution can reproduce round 1."""
    tmp_path = tmp_path_factory.mktemp("receipts")
    signer = HmacTestSigner(b"secret", "validator")
    loop = _make_loop(tmp_path, "gen",
                      _fake_transport(GOOD_REWRITE, red_breaks=False),
                      signer=signer)
    miners_blue = [MinerInfo(uid=1, endpoint="http://miner",
                             coldkey="ckB")]
    miners_red = [MinerInfo(uid=2, endpoint="http://miner",
                            coldkey="ckR")]
    first = loop.run_round("verify1", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
                           miners_blue, miners_red,
                           block_hash="0x" + "ab" * 32)
    second = loop.run_round("verify2", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
                            miners_blue, miners_red,
                            block_hash="0x" + "cd" * 32)
    return first, second


def _statuses(report):
    return {c["name"]: c["status"] for c in report["checks"]}


def test_derive_seed_mirror_matches_validator_loop():
    assert derive_seed("0xabc", "r1") == loop_derive_seed("0xabc", "r1")


def test_verify_generated_receipt_and_prev_linkage(generated_receipts):
    first, second = generated_receipts
    report, code = verify_round_receipt(first)
    assert code == 0 and report["verdict"] == "pass"
    statuses = _statuses(report)
    assert statuses["receipt_hash"] == "pass"
    assert statuses["seed"] == "pass"
    assert statuses["weights_sanity"] == "pass"
    # HmacTestSigner is not sr25519: skipped, never passed.
    assert statuses["signature"] == "skipped"
    assert report["duckdb_version"]

    report, code = verify_round_receipt(second, prev=first)
    assert code == 0
    assert _statuses(report)["prev_receipt_hash"] == "pass"
    # Wrong previous receipt breaks linkage.
    report, code = verify_round_receipt(second, prev=second)
    assert code == 1
    assert _statuses(report)["prev_receipt_hash"] == "fail"
    # Chain-directory lookup finds the previous receipt.
    report, code = verify_round_receipt(
        second, chain_receipts=[first, second])
    assert code == 0
    report, code = verify_round_receipt(second, chain_receipts=[second])
    assert code == 1


def test_verify_receipt_tamper_detection(generated_receipts):
    first, _ = generated_receipts
    tampered = json.loads(json.dumps(first))
    tampered["blue_scores"]["1"] = 0.99
    report, code = verify_round_receipt(tampered)
    assert code == 1 and _statuses(report)["receipt_hash"] == "fail"

    # Rehashing a tampered seed fixes the hash but not the seed check.
    reseeded = json.loads(json.dumps(first))
    reseeded["seed"] = int(reseeded["seed"]) + 1
    reseeded["receipt_hash"] = recompute_receipt_hash(reseeded)
    report, code = verify_round_receipt(reseeded)
    assert code == 1
    assert _statuses(report)["receipt_hash"] == "pass"
    assert _statuses(report)["seed"] == "fail"


def test_verify_signature_sr25519_or_skipped(generated_receipts,
                                             monkeypatch):
    first, _ = generated_receipts
    receipt = json.loads(json.dumps(first))
    receipt["signer_hotkey"] = "5FakeHotkeyForTestOnly"
    receipt["signature"] = "01" * 64
    # Without substrateinterface this must skip, not pass. (Signature
    # fields are excluded from the hash, so hash still passes.)
    monkeypatch.setitem(sys.modules, "substrateinterface", None)
    report, code = verify_round_receipt(receipt)
    assert _statuses(report)["signature"] == "skipped"
    assert code == 0

    def fake_module(verdict):
        class Keypair:
            def __init__(self, ss58_address=None):
                self.ss58_address = ss58_address

            def verify(self, message, signature):
                return verdict and message == \
                    receipt["receipt_hash"].encode()
        return types.SimpleNamespace(Keypair=Keypair)

    monkeypatch.setitem(sys.modules, "substrateinterface",
                        fake_module(True))
    report, code = verify_round_receipt(receipt)
    assert _statuses(report)["signature"] == "pass" and code == 0
    monkeypatch.setitem(sys.modules, "substrateinterface",
                        fake_module(False))
    report, code = verify_round_receipt(receipt)
    assert _statuses(report)["signature"] == "fail" and code == 1


def test_reexecution_demo_and_not_reexecutable(generated_receipts):
    first, _ = generated_receipts
    # Embedded seed+DDL+submissions now re-execute without --task.
    report, code = verify_round_receipt(first, reexecute=True)
    assert code == 0, report
    assert _statuses(report)["reexecution"] == "pass"
    # Stripped receipt is honestly not_reexecutable.
    stripped = {k: v for k, v in first.items()
                if k not in ("blue_submissions", "ddl", "seed",
                             "original_sql")}
    report, code = verify_round_receipt(stripped, reexecute=True)
    assert code == 2 and report["verdict"] == "insufficient_data"

    report, code = verify_round_receipt(
        first, reexecute=True, task_name="demo",
        blue_submissions=[{"uid": 1, "sql": GOOD_REWRITE}])
    assert code == 0, report
    check = next(c for c in report["checks"]
                 if c["name"] == "reexecution")
    assert check["status"] == "pass"
    assert max(check["diffs"].values()) <= 1e-9
    assert check["duckdb_version"] == report["duckdb_version"]
    assert check["claimed_baseline_work"] == \
        check["reexecuted_baseline_work"]


def test_verify_receipt_cli_exit_codes(generated_receipts, tmp_path,
                                       capsys):
    first, second = generated_receipts
    spec = importlib.util.spec_from_file_location(
        "verify_receipt", ROOT / "scripts/verify_receipt.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    first_path = tmp_path / "round_verify1.json"
    second_path = tmp_path / "round_verify2.json"
    first_path.write_text(json.dumps(first))
    second_path.write_text(json.dumps(second))

    assert cli.main([str(second_path), "--prev", str(first_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "pass"

    tampered = json.loads(json.dumps(first))
    tampered["red_weights_mechid_1"] = {"2": 1.0}
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered))
    assert cli.main([str(tampered_path)]) == 1
    capsys.readouterr()

    assert cli.main([str(first_path), "--reexecute"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert _statuses(report)["reexecution"] == "pass"

    assert cli.main([str(tmp_path / "missing.json")]) == 2
    capsys.readouterr()


def test_two_validator_consensus_identical_weights_and_scores(tmp_path):
    signer = HmacTestSigner(b"secret", "validator")
    receipts = []
    for name in ("validator_a", "validator_b"):
        loop = _make_loop(
            tmp_path, name,
            _fake_transport(BUGGY_REWRITE, red_breaks=True),
            signer=signer)
        receipts.append(loop.run_round(
            "consensus1", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
            [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckB")],
            [MinerInfo(uid=2, endpoint="http://miner", coldkey="ckR")],
            block_hash="0x" + "ef" * 32,
            hidden_databases=HIDDEN_DATABASES))
    a, b = receipts
    # Buggy Blue slashed, nominal Red bounty earned; fresh coldkey
    # has no bond, so bounty escrows and mechid 1 burns. Both
    # validators still agree exactly.
    assert a["blue_scores"]["1"] < 0 and a["red_scores"]["2"] > 0
    assert a["bounty_payable"]["2"] == 0.0
    assert a["bounty_escrowed"]["2"] > 0
    for field_name in ("seed", "blue_scores", "red_scores",
                       "adjusted_blue", "adjusted_red",
                       "blue_weights_mechid_0", "red_weights_mechid_1",
                       "standing_best_work"):
        assert a[field_name] == b[field_name], field_name
    assert a["blue_weights_mechid_0"] == {"0": 1.0}
    assert a["red_weights_mechid_1"] == {"0": 1.0}
