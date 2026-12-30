import json, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.public_validator import append_log, refuse_unsafe, run_once

def test_refuses_live_env_and_wallet():
    with pytest.raises(SystemExit): refuse_unsafe({"SAMEROWS_DRY_RUN":"false"})
    with pytest.raises(SystemExit): refuse_unsafe({"SAMEROWS_WALLET":"x"})
    refuse_unsafe({"SAMEROWS_DRY_RUN":"true"})

def test_run_once_logs_dry_receipt(tmp_path):
    class FakeLoop:
        def run_round(self, *a, **k):
            return {"receipt_hash":"abc","prev_receipt_hash":"",
                    "errors":[],"blue_scores":{"1":0.4},"red_scores":{}}
    entry = run_once(tmp_path, [], [], loop_factory=lambda d: FakeLoop())
    assert entry["mode"] == "dry-run-public"
    assert entry["chain_weights_submitted"] is False
    assert entry["receipt_hash"] == "abc"
    lines = (tmp_path/"public_round_log.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["round_id"] == entry["round_id"]
    assert json.loads((tmp_path/"latest.json").read_text())["receipt_hash"]=="abc"

def test_failure_logged_not_hidden(tmp_path):
    class Boom:
        def run_round(self,*a,**k): raise RuntimeError("miner auth failed")
    entry = run_once(tmp_path, [], [], loop_factory=lambda d: Boom())
    assert "miner auth failed" in entry["errors"][0]["error"]

def test_log_rotation(tmp_path):
    for i in range(5): append_log(tmp_path, {"round_id":str(i)}, keep=3)
    assert len((tmp_path/"public_round_log.jsonl").read_text().splitlines())==3
