"""Gaps 2-4: public miners, one-command verify, swap drafts."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import serve_axon
import verify_live_testnet as verify


def test_verify_offline_passes_on_captured_live011():
    report = verify.verify_offline()
    assert report["status"] == "pass", report["checks"]
    assert report["explorer"]["mechid_0"].endswith("8753074-0007")
    assert report["explorer"]["mechid_1"].endswith("8753077-0006")


def test_verify_offline_fails_on_tampered_extrinsic(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    live = json.loads((ROOT / "docs/LIVE_ROUND_011.json").read_text())
    live["extrinsics"]["mechid_0"] = "1-0001"
    (docs / "LIVE_ROUND_011.json").write_text(json.dumps(live))
    assert verify.verify_offline(tmp_path)["status"] == "fail"


def test_serve_axon_plan_rejects_domains_and_private_ips():
    with pytest.raises(ValueError):
        serve_axon.build_plan("miner_blue", "blue",
                              "samerows.duckdns.org", 8091)
    with pytest.raises(ValueError):
        serve_axon.build_plan("miner_blue", "blue", "127.0.0.1", 8091)
    with pytest.raises(ValueError):
        serve_axon.build_plan("miner_blue", "blue", "93.184.216.34",
                              8091, network="finney")


def test_serve_axon_plan_endpoint():
    plan = serve_axon.build_plan("miner_red", "red", "93.184.216.34",
                                 8092)
    assert plan["endpoint"] == "http://93.184.216.34:8092"
    assert plan["netuid"] == 746


def test_public_miner_units_require_auth_and_pin():
    deploy = ROOT / "deploy" / "public-miners"
    for name in ("miner-blue.env.example", "miner-red.env.example"):
        text = (deploy / name).read_text()
        assert "SAMEROWS_REQUIRE_AUTH=true" in text
        assert "SAMEROWS_VALIDATOR_HOTKEYS=5Dhv" in text
        assert "SAMEROWS_PINNED_DUCKDB_VERSION=" in text
    blue = (deploy / "samerows-miner-blue.service").read_text()
    red = (deploy / "samerows-miner-red.service").read_text()
    assert "--port 8091" in blue and "--port 8092" in red
    assert "MemoryMax=512M" in blue


def test_public_miners_doc_states_hotkey_risk():
    text = (ROOT / "docs/PUBLIC_MINERS.md").read_text()
    assert "Never copy a coldkey private key" in text
    assert "DEPLOYED" in text
    assert "8753335-0009" in text and "8753339-0007" in text


def test_swap_drafts_cover_both_rivals():
    text = (ROOT / "docs/SWAP_TEST.md").read_text()
    assert "ClearNet (NetUID 776)" in text
    assert "AXIOM (NetUID 760)" in text
    assert "not sent" in text


def test_site_wording_realtime_mechanism_captured_chain():
    html = (ROOT / "site/index.html").read_text()
    assert "live mechanism, captured chain proof below" in html
    assert "8753074-0007" in html and "8753077-0006" in html
    assert "chain weights live on NetUID 746" not in html


def test_axon_endpoint_reads_neurons_string_shape():
    class Neuron:
        def __init__(self, uid, axon):
            self.uid, self.axon = uid, axon
    class Meta:  # current SDK: neurons list, no .axons attribute
        neurons = [Neuron(0, None), Neuron(1, "13.60.95.31:8091"),
                   Neuron(2, "13.60.95.31:8092")]
    assert verify.axon_endpoint(Meta(), 0) is None
    assert verify.axon_endpoint(Meta(), 1) == "13.60.95.31:8091"
    assert verify.axon_endpoint(Meta(), 2) == "13.60.95.31:8092"


def test_axon_endpoint_reads_legacy_axons_shape():
    class Axon:
        def __init__(self, ip, port):
            self.ip, self.port = ip, port
    class Meta:
        axons = [Axon("0.0.0.0", 0), Axon("13.60.95.31", 8091),
                 {"ip": "13.60.95.31", "port": 8092}]
    assert verify.axon_endpoint(Meta(), 0) is None
    assert verify.axon_endpoint(Meta(), 1) == "13.60.95.31:8091"
    assert verify.axon_endpoint(Meta(), 2) == "13.60.95.31:8092"
