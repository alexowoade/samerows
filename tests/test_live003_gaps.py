"""live003 receipt gaps: signer wiring, real block hash, identity merge."""
import importlib.util
import json
import sys
import pytest
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from neurons.auth import HmacTestSigner
from neurons.chain import ChainAdapter, read_block_hash
from neurons.validator_loop import MinerInfo, ValidatorLoop
from samerows.sandbox import commit_hash
from samerows.tasks import (ALLOWED_TABLES, DDL, GOOD_REWRITE,
                            HIDDEN_DATABASES, ORIGINAL_SQL)

ROOT = Path(__file__).resolve().parents[1]
HASH = "0x" + "ab" * 32


def _load_run_live_round():
    spec = importlib.util.spec_from_file_location(
        "run_live_round", ROOT / "scripts/run_live_round.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- 1. signer -------------------------------------------------------

def test_resolve_signer_fake_and_missing(capsys):
    mod = _load_run_live_round()
    signer = HmacTestSigner(b"secret", "validator")
    assert mod._resolve_signer(ChainAdapter(signer=signer)) is signer

    class Broken:
        def _resolve_signer(self):
            raise RuntimeError("no wallet")

    assert mod._resolve_signer(Broken()) is None
    assert "unsigned" in capsys.readouterr().err


def test_loop_signer_from_chain_signs_receipt_and_headers(tmp_path):
    signer = HmacTestSigner(b"secret", "validator")
    seen_headers = []
    store = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        payload = json.loads(request.content)
        path = request.url.path
        if path == "/reveal":
            salt, text = store.pop(payload["role"])
            return httpx.Response(200, json={
                "revealed": True, "salt": salt, "payload": text})
        if path == "/blue/commit":
            body = {"rewrite_sql": GOOD_REWRITE}
            role = "blue"
        else:  # red finds no break in the good rewrite
            return httpx.Response(200, json={"found": False,
                                             "commit_hash": None})
        text = json.dumps(body, sort_keys=True)
        store[role] = ("salt", text)
        return httpx.Response(200, json={
            "commit_hash": commit_hash(payload["uid"], "salt", text),
            "found": True})

    client = httpx.Client(transport=httpx.MockTransport(handler),
                          base_url="http://miner")
    # No explicit loop signer: chain-injected signer must be picked up.
    loop = ValidatorLoop(chain=ChainAdapter(signer=signer), dry_run=True,
                         ledger_path=tmp_path / "l.json",
                         receipts_dir=tmp_path / "r",
                         state_path=tmp_path / "s.json",
                         http_client=client)
    receipt = loop.run_round(
        "signed1", ORIGINAL_SQL, DDL, ALLOWED_TABLES,
        [MinerInfo(uid=1, endpoint="http://miner", coldkey="ckB")],
        [MinerInfo(uid=2, endpoint="http://miner", coldkey="ckR")],
        block_hash=HASH, hidden_databases=HIDDEN_DATABASES)
    assert receipt["signer_hotkey"] == signer.hotkey
    assert receipt["signature"] == signer.sign(
        receipt["receipt_hash"].encode()).hex()
    assert seen_headers and all(
        h.get("x-samerows-auth") == "btauth/1"
        and h.get("x-samerows-hotkey") == signer.hotkey
        and h.get("x-samerows-signature")
        for h in seen_headers)


# --- 2. real block hash ----------------------------------------------

def test_read_block_hash_substrate_first():
    sub = types.SimpleNamespace(substrate=types.SimpleNamespace(
        get_block_hash=lambda block: HASH))
    assert read_block_hash(sub, 8697988) == HASH


def test_read_block_hash_kwargs_bytes_and_dict_shapes():
    sub = types.SimpleNamespace(substrate=types.SimpleNamespace(
        get_block_hash=lambda block_number=None: bytes.fromhex("cd" * 32)))
    assert read_block_hash(sub, 7) == "0x" + "cd" * 32

    sub = types.SimpleNamespace(
        blocks=types.SimpleNamespace(hash=lambda block: {"hash": HASH}))
    assert read_block_hash(sub, 7) == HASH

    sub = types.SimpleNamespace(
        block_info=lambda block: types.SimpleNamespace(block_hash=HASH))
    assert read_block_hash(sub, 7) == HASH


def test_read_block_hash_erroring_surface_falls_through():
    def boom(block):
        raise RuntimeError("rpc down")

    sub = types.SimpleNamespace(
        substrate=types.SimpleNamespace(get_block_hash=boom),
        get_block_hash=lambda block: HASH)
    assert read_block_hash(sub, 7) == HASH


def test_read_block_hash_no_predictable_fallback():
    # A predictable block:<n> seed defeats commit-reveal: raise instead.
    with pytest.raises(RuntimeError):
        read_block_hash(types.SimpleNamespace(), 8697988)
    # A block number / empty reply is never dressed up as a hash.
    sub = types.SimpleNamespace(get_block_hash=lambda block: block)
    with pytest.raises(RuntimeError):
        read_block_hash(sub, 8697988)
    sub = types.SimpleNamespace(get_block_hash=lambda block: "")
    with pytest.raises(RuntimeError):
        read_block_hash(sub, 8697988)


# --- 3. discover identity merge --------------------------------------

def test_merge_discovered_fills_identity_keeps_cli_endpoint():
    mod = _load_run_live_round()
    cli = mod._parse_miners(["1@http://127.0.0.1:8091",
                             "9@http://127.0.0.1:9999"])
    discovered = [MinerInfo(uid=1, endpoint="http://1.2.3.4:8091",
                            hotkey="hk1", coldkey="ck1"),
                  MinerInfo(uid=2, endpoint="", hotkey="hk2",
                            coldkey="ck2")]
    merged = mod._merge_discovered(cli, discovered)
    assert merged[0].endpoint == "http://127.0.0.1:8091"
    assert merged[0].hotkey == "hk1" and merged[0].coldkey == "ck1"
    assert merged[1].uid == 9 and merged[1].coldkey == ""  # unmatched


# --- sanity additions -------------------------------------------------

BLUE_COLDKEY = "5EPPCH5hED85eb4LdgxTNyNo4KK8CX68iyt5DcPuhns4jsZq"
RED_COLDKEY = "5GbNW7HEKxWfdDkfCKZemEdTnm55NfwqE3WUtkoSSNhJFT7j"


def test_read_block_hash_is_66_char_0x_when_substrate_available():
    sub = types.SimpleNamespace(substrate=types.SimpleNamespace(
        get_block_hash=lambda block: HASH))
    got = read_block_hash(sub, 8697988)
    assert got == HASH and len(got) == 66 and got.startswith("0x")
    int(got[2:], 16)  # parses as hex
    # Short / non-32-byte hex is not a block hash: raise, no fallback.
    sub = types.SimpleNamespace(substrate=types.SimpleNamespace(
        get_block_hash=lambda block: "0xabc123"))
    with pytest.raises(RuntimeError):
        read_block_hash(sub, 8697988)


def test_miner_require_auth_env_path(monkeypatch):
    """SAMEROWS_REQUIRE_AUTH=true: unsigned miner calls 401, health open."""
    import importlib

    from fastapi.testclient import TestClient

    import neurons.miner as miner

    monkeypatch.setenv("SAMEROWS_REQUIRE_AUTH", "true")
    try:
        reloaded = importlib.reload(miner)
        client = TestClient(reloaded.app, raise_server_exceptions=False)
        assert client.get("/health").status_code == 200
        resp = client.post("/blue/commit", json={
            "uid": 1, "round_id": "r", "original_sql": ORIGINAL_SQL,
            "ddl": DDL, "allowed_tables": sorted(ALLOWED_TABLES)})
        assert resp.status_code == 401
        assert "auth_failed" in resp.json()["error"]
    finally:
        monkeypatch.delenv("SAMEROWS_REQUIRE_AUTH", raising=False)
        importlib.reload(miner)


def test_merged_coldkeys_bind_receipt_debt_ck_keys(tmp_path):
    """CLI UID1/UID2 + metagraph merge -> debt keyed ck:<real coldkey>."""
    from samerows.tasks import BUGGY_REWRITE, COUNTEREXAMPLE_ROWS

    mod = _load_run_live_round()
    discovered = [
        MinerInfo(uid=1, endpoint="", hotkey="hkBlue",
                  coldkey=BLUE_COLDKEY),
        MinerInfo(uid=2, endpoint="", hotkey="hkRed",
                  coldkey=RED_COLDKEY)]
    blue = mod._merge_discovered(
        mod._parse_miners(["1@http://miner"]), discovered)
    red = mod._merge_discovered(
        mod._parse_miners(["2@http://miner"]), discovered)
    assert blue[0].coldkey == BLUE_COLDKEY
    assert red[0].coldkey == RED_COLDKEY

    store = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        path = request.url.path
        if path == "/reveal":
            salt, text = store.pop(payload["role"])
            return httpx.Response(200, json={
                "revealed": True, "salt": salt, "payload": text})
        if path == "/blue/commit":
            body, role = {"rewrite_sql": BUGGY_REWRITE}, "blue"
        else:
            body, role = {"target_canonical_hash":
                          payload["target_canonical_hash"],
                          "rows_by_table": COUNTEREXAMPLE_ROWS}, "red"
        text = json.dumps(body, sort_keys=True)
        store[role] = ("salt", text)
        return httpx.Response(200, json={
            "commit_hash": commit_hash(payload["uid"], "salt", text),
            "found": True})

    client = httpx.Client(transport=httpx.MockTransport(handler),
                          base_url="http://miner")
    loop = ValidatorLoop(chain=ChainAdapter(), dry_run=True,
                         ledger_path=tmp_path / "l.json",
                         receipts_dir=tmp_path / "r",
                         state_path=tmp_path / "s.json",
                         http_client=client)
    receipt = loop.run_round(
        "ckbind1", ORIGINAL_SQL, DDL, ALLOWED_TABLES, blue, red,
        block_hash=HASH, hidden_databases=HIDDEN_DATABASES)
    assert receipt["blue_scores"]["1"] < 0       # buggy, slashed
    assert receipt["red_scores"]["2"] > 0        # break paid
    # Debt binds to the merged coldkeys, never uid: fallbacks.
    assert receipt["debt"].get(f"ck:{BLUE_COLDKEY}", 0) > 0
    assert not any(k.startswith("uid:") for k in receipt["debt"])
    saved = json.loads((tmp_path / "l.json").read_text())
    assert f"ck:{BLUE_COLDKEY}" in saved["debt"]
