"""Escrow static checks, Postgres-parity honesty, proof-site checks.

No chain, no deployment, no network: the escrow is checked by
parsing its source (compile result recorded in contracts/README.md,
solc 0.8.24 via py-solc-x, 20 Dec 2026), the parity script must
refuse honestly without a database, and the static site must carry
the real captured numbers without claiming to be live.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOL = (ROOT / "contracts" / "SameRowsEscrow.sol").read_text()
ESCROW_README = (ROOT / "contracts" / "README.md").read_text()
SITE = (ROOT / "site" / "index.html").read_text()
PARITY_DOC = (ROOT / "docs" / "WAREHOUSE_PARITY.md").read_text()

RECEIPT_HASH = ("568745406c069b94cde235aa283c8cd79177b4999ec007a3592"
                "d2f4d2b45c79f")
BLOCK_HASH = ("0xc4737c23bcc59dd9e1e88af63f983747abf485eeab692d9b31a"
              "06071e26a2639")
SIGNER = "5DhvWCraWcLvH2UEjbNR24Kvpz5wU69cTVEpX9fBxEX9ZRCz"


# --- escrow: static source checks -------------------------------------

def test_escrow_open_locks_query_hash_with_min_timeout():
    assert re.search(
        r"function open\(bytes32 jobId, bytes32 queryHash,\s*"
        r"uint64 timeoutSeconds\) external payable nonReentrant", SOL)
    assert "if (timeoutSeconds < 60) revert TimeoutTooShort();" in SOL
    assert "if (queryHash == bytes32(0)) revert EmptyQueryHash();" in SOL
    assert "if (msg.value == 0) revert ZeroAmount();" in SOL
    assert "if (jobs[jobId].status != Status.None) revert JobExists();" in SOL


def test_escrow_settle_only_validator_supplies_payee_and_receipt():
    assert re.search(
        r"function settle\(bytes32 jobId, address payee, "
        r"bytes32 receiptHash\)\s*external onlyValidator nonReentrant",
        SOL)
    assert "modifier onlyValidator()" in SOL
    assert "if (msg.sender != validator) revert NotValidator();" in SOL
    assert "if (receiptHash == bytes32(0)) revert ReceiptMismatch();" in SOL
    assert "job.receiptHash = receiptHash;" in SOL
    assert "job.payee = payee;" in SOL


def test_escrow_reentrancy_guard_and_effects_before_transfers():
    assert "modifier nonReentrant()" in SOL
    assert "if (_lock == 2) revert Reentrant();" in SOL
    settle = SOL[SOL.index("function settle("):SOL.index("function refund(")]
    # status/amount are finalised before any _send call
    assert settle.index("job.status = Status.Settled;") < settle.index("_send(")
    assert settle.index("job.amount = 0;") < settle.index("_send(")
    refund = SOL[SOL.index("function refund("):SOL.index("function _send(")]
    assert refund.index("job.status = Status.Refunded;") < refund.index("_send(")
    assert "if (block.timestamp < job.deadline) revert DeadlineNotReached();" in SOL


def test_escrow_treasury_buyback_bps_split():
    assert "uint16 public treasuryBps;" in SOL
    assert "uint16 public buybackBps;" in SOL
    assert "uint256 treasuryAmount = (amount * treasuryBps) / 10_000;" in SOL
    assert "uint256 buybackAmount = (amount * buybackBps) / 10_000;" in SOL
    assert ("uint256 payeeAmount = amount - treasuryAmount "
            "- buybackAmount;") in SOL
    # split can never exceed 100% at construction or rotation
    assert SOL.count("> 10_000") >= 2
    assert "revert BadSplit();" in SOL


def test_escrow_precompiles_labelled_to_confirm():
    assert "address(0x0802)" in SOL
    assert "address(0x0814)" in SOL
    assert "interface IMetagraph" in SOL
    assert "interface IGamma" in SOL
    assert SOL.count("TO CONFIRM") >= 3
    assert "btcli evm abi" in SOL
    # money path never calls the assumed precompiles
    money = SOL[SOL.index("function open("):SOL.index("function _send(")]
    assert "metagraph." not in money
    assert "gamma." not in money


def test_escrow_readme_compile_result_and_runbook():
    # compile actually run 20 Dec 2026, recorded honestly
    assert "compiled clean" in ESCROW_README
    assert "0.8.24" in ESCROW_README
    assert "py-solc-x" in ESCROW_README
    assert "NOT deployed" in ESCROW_README
    # runbook: confirm ABIs, chain 945, open -> settle live005, verify
    assert "btcli evm abi metagraph" in ESCROW_README
    assert "btcli evm abi gamma" in ESCROW_README
    assert "945" in ESCROW_README
    assert "0x" + RECEIPT_HASH in ESCROW_README
    assert "8700112-0006" in ESCROW_README
    assert "8700115-0006" in ESCROW_README
    assert "TO CONFIRM" in ESCROW_README


@pytest.mark.skipif(shutil.which("solc") is None,
                    reason="solc not installed; compile was verified "
                           "via py-solc-x in /tmp, see contracts/README.md")
def test_escrow_compiles_with_solc_if_present(tmp_path):
    out = subprocess.run(
        ["solc", "--bin", str(ROOT / "contracts" / "SameRowsEscrow.sol")],
        capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "SameRowsEscrow" in out.stdout


# --- postgres parity: honest refusal without a database ----------------

def _run_parity(env_extra):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "postgres_parity.py")],
        capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)


def test_parity_script_exits_2_without_database():
    try:
        import psycopg  # noqa: F401
        has_psycopg = True
    except ImportError:
        has_psycopg = False
    result = _run_parity({})
    assert result.returncode == 2
    assert "NOT MEASURED" in result.stderr
    if has_psycopg:
        assert "DATABASE_URL" in result.stderr
    else:
        assert "psycopg" in result.stderr
    # no fabricated correlation on the refusal path
    assert "Spearman rho" not in result.stdout
    assert "rho" not in result.stdout.lower()


def test_parity_script_source_measures_what_it_claims():
    src = (ROOT / "scripts" / "postgres_parity.py").read_text()
    assert "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)" in src
    assert "Shared Hit Blocks" in src
    assert "Shared Read Blocks" in src
    assert "Local Hit Blocks" in src  # TEMP tables report Local
    assert "Execution Time" in src
    assert "DATABASE_URL" in src
    assert "import psycopg" in src
    assert "def spearman(" in src
    # captured fallback values are the real PROOF.md benchmark table
    assert '"correlated_subquery_decorrelation": (26735, 16000)' in src
    assert '"window_rank_vs_correlated_count": (101171, 40200)' in src


def test_parity_spearman_math():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import postgres_parity as parity
    finally:
        sys.path.pop(0)
    assert parity.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert parity.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == -1.0
    assert parity.spearman([1, 1, 2], [5, 5, 9]) == 1.0  # ties
    assert parity.spearman([1, 2], [1, 2]) is None


def test_warehouse_parity_doc_records_measured_run():
    assert "MEASURED 30 Dec 2026" in PARITY_DOC
    assert "0.822" in PARITY_DOC and "0.959" in PARITY_DOC
    assert "PostgreSQL 16.2" in PARITY_DOC
    assert "scripts/postgres_parity.py" in PARITY_DOC
    assert 'pip install "psycopg[binary]"' in PARITY_DOC
    assert "DATABASE_URL=" in PARITY_DOC
    # limits stay attached to the numbers
    assert "not a" in PARITY_DOC and "warehouse cost guarantee" in PARITY_DOC
    assert "not_in_to_not_exists_billing" in PARITY_DOC



# --- static proof site ---------------------------------------------------

def test_site_headline_and_real_captured_numbers():
    assert "Same rows." in SITE
    assert "Less work." in SITE
    assert "Break it if you can." in SITE
    assert "NetUID 746" in SITE
    assert "captured 19" in SITE and "20 Dec 2026" in SITE
    assert "0.5509433962264151" in SITE
    assert "0.4490566037735849" in SITE
    assert "{0: 1.0}" in SITE
    assert "8700112-0006" in SITE
    assert "8700115-0006" in SITE
    assert RECEIPT_HASH in SITE
    assert BLOCK_HASH in SITE
    assert SIGNER in SITE
    assert "7/7" in SITE and "2/7" in SITE
    assert "20/20" in SITE
    assert "26735" in SITE and "16000" in SITE and "40.2%" in SITE
    assert "410210" in SITE and "101171" in SITE  # benchmark table
    assert "https://github.com/alexowoade/samerows" in SITE


def test_site_no_fake_live_wording_no_cdn():
    lowered = SITE.lower()
    for phrase in ("live now", "streaming",
                   "currently live", "live data", "live feed",
                   "updates automatically", "auto-refresh"):
        assert phrase not in lowered, phrase
    # Realtime judge test is real since 25 Dec 2026, but must stay
    # labelled dry-run weights with no chain transaction.
    assert "realtime" in lowered
    assert "dry-run weights" in lowered
    assert "no chain transaction" in lowered
    assert "samerows-api.duckdns.org" in lowered
    assert "live008" in lowered and "staged" in lowered
    assert "8737334-0006" in SITE and "8737337-0006" in SITE
    # no external scripts/styles/fonts/images: only anchor hrefs leave
    assert not re.search(r'<script[^>]+src=', SITE)
    assert not re.search(r'<link[^>]+href=', SITE)
    assert not re.search(r'<img[^>]+src=', SITE)
    assert "cdn" not in lowered


def test_site_receipt_verifier_present_and_correct_shape():
    assert "crypto.subtle" in SITE
    assert "SHA-256" in SITE
    assert "receipt_hash" in SITE
    assert "signer_hotkey" in SITE
    assert "signature" in SITE
    assert "canonicalPythonJson" in SITE
    assert "parseJsonPreservingNumbers" in SITE
    # synthetic example is labelled, and its hash really recomputes
    assert "synthetic-example-not-a-real-round" in SITE
    payload = {
        "round_id": "synthetic-example-not-a-real-round",
        "netuid": 746,
        "blue_weights_mechid_0": {"0": 0.4490566037735849,
                                  "1": 0.5509433962264151},
        "red_weights_mechid_1": {"0": 1.0},
        "timestamp_ns": 1766200000000000000,
        "prev_receipt_hash": "",
    }
    expected = hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()).hexdigest()
    assert expected in SITE


def test_site_red_break_stepper():
    assert "region_x" in SITE
    assert "no orders" in SITE
    assert "inner join" in SITE.lower()
    assert "LEFT JOIN" in SITE
    assert "rows_differ" in SITE
    assert "stepNext" in SITE and "stepPrev" in SITE


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not installed for JS verifier check")
def test_site_verifier_js_matches_python_canonical(tmp_path):
    script = re.search(r"<script>(.*)</script>", SITE, re.S).group(1)
    start = script.index("function parseJsonPreservingNumbers")
    end = script.index("var SYNTHETIC_EXAMPLE")
    harness = script[start:end] + """
const fs = require('fs');
(async () => {
  const text = fs.readFileSync(process.argv[2], 'utf8');
  const ok = await verifyReceiptText(text);
  const bad = await verifyReceiptText(
    text.replace('0.5509433962264151', '0.5509433962264152'));
  console.log(JSON.stringify({match: ok.match, tampered: bad.match,
                              recomputed: ok.recomputed}));
})();
"""
    js_file = tmp_path / "verifier.js"
    js_file.write_text(harness)
    payload = {
        "round_id": "synthetic-example-not-a-real-round",
        "netuid": 746,
        "blue_weights_mechid_0": {"0": 0.4490566037735849,
                                  "1": 0.5509433962264151},
        "red_weights_mechid_1": {"0": 1.0},
        "timestamp_ns": 1766200000000000000,
        "prev_receipt_hash": "",
    }
    receipt = dict(payload)
    receipt["receipt_hash"] = hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()).hexdigest()
    receipt["signature"] = None
    receipt["signer_hotkey"] = None
    receipt_file = tmp_path / "receipt.json"
    receipt_file.write_text(json.dumps(receipt, indent=2, sort_keys=True))
    out = subprocess.run(["node", str(js_file), str(receipt_file)],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["match"] is True
    assert result["tampered"] is False
    assert result["recomputed"] == receipt["receipt_hash"]
