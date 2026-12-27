import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[1]

from scripts.anti_gaming_report import report as anti_gaming_report
from scripts.rehearse_miner import rehearse


def test_rehearsal_passes_wallet_free():
    r = rehearse()
    assert r["status"] == "pass"
    assert all(r["checks"].values())
    assert r["scores"]["echo"] == 0.0
    assert r["scores"]["blue_good"] > 0
    assert r["scores"]["buggy_blue_slashed"] < 0


def test_anti_gaming_table_invariants():
    data = anti_gaming_report()
    assert data["status"] == "pass"
    rows = {r["scenario"]: r for r in data["rows"]}
    assert rows["echo"]["score"] == 0.0
    assert rows["exact_clone_second_hotkey"]["score"] == 0.0
    assert rows["alias_clone_second_hotkey"]["score"] == 0.0
    assert rows["sybil_second_hotkey_same_coldkey"]["score"] == 0.0
    assert abs(rows["cosmetic_pair_combined"]["score"]
               - data["solo_good_score"]) < 1e-9
    assert rows["self_attack_combined"]["score"] < 0
    assert rows["fresh_blue_bounty_payable_now"]["score"] == 0.0


def test_top5_docs_present_and_honest():
    trial = (ROOT / "docs/INDEPENDENT_MINER_TRIAL.md").read_text()
    assert "No independent miner" in trial
    assert "rehearse_miner.py" in trial
    log = (ROOT / "docs/ROUND_LOG.md").read_text()
    for token in ("8753074-0007", "8753654-0006", "live012",
                  "operator-run"):
        assert token in log
    readme = (ROOT / "README.md").read_text()
    for token in ("Submission checklist", "Status and limitations",
                  "Anti-gaming, quantified", "anti_gaming_report.py",
                  "INDEPENDENT_MINER_TRIAL.md"):
        assert token in readme
    site = (ROOT / "site/index.html").read_text()
    for token in ('id="round-log"', "8753654-0006",
                  "anti_gaming_report.py", "no independent miner yet"):
        assert token in site
    # Stale claim removed everywhere it appeared.
    for path in ("README.md", "docs/SWAP_TEST.md", "docs/PROOF.md"):
        assert "not sent" not in (ROOT / path).read_text()
