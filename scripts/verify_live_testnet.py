"""One-command verification of SameRows on Bittensor testnet NetUID 746.

Offline (receipts only, no network):
  python scripts/verify_live_testnet.py --offline

Live read-only (needs bittensor, requirements-chain.txt):
  python scripts/verify_live_testnet.py --require-applied

Checks subnet identity expectations, UID 0/1/2 hotkeys, mechanism
count, commit-reveal, axon advertisements (warning unless
--require-axons), revealed weights when the SDK exposes them, and
the captured live013 timelocked weight extrinsics (latest), while
retaining the live011 revealed-weight proof. Never submits a
transaction and never needs a wallet. Exit 0 only if every required
check passes; warnings are printed but do not fail the run.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXPECTED = {
    "netuid": 746,
    "network": "test",
    "name": "SameRows",
    "hotkeys": {
        0: "5DhvWCraWcLvH2UEjbNR24Kvpz5wU69cTVEpX9fBxEX9ZRCz",
        1: "5DWeyqoJV4AKFXH7kDbyefFdg3pGS5JbMHpivrQHTJ6h4zdD",
        2: "5G1VhiJVdHvumAXKVueNGHDPqWotBeU2s8uxeU5JGGq7f852",
    },
    "mechanism_count": 2,
    "commit_reveal_enabled": True,
    "latest_round": "live013",
    "latest_extrinsics": {"mechid_0": "8753651-0006",
                          "mechid_1": "8753654-0006"},
    "live011_extrinsics": {"mechid_0": "8753074-0007",
                           "mechid_1": "8753077-0006"},
    "live011_revealed_uid1": 0.029298061114155793,
}
EXTRINSIC_RE = re.compile(r"^\d+-\d{4}$")


def _check(checks, name, ok, detail="", required=True):
    checks.append({"name": name, "ok": bool(ok),
                   "required": required, "detail": str(detail)[:300]})


def verify_offline(root: Path = ROOT) -> dict:
    checks = []
    try:
        live = json.loads(
            (root / "docs" / "LIVE_ROUND_013.json").read_text())
        live011 = json.loads(
            (root / "docs" / "LIVE_ROUND_011.json").read_text())
    except Exception as exc:
        _check(checks, "live013_summary_readable", False, exc)
        return {"status": "fail", "mode": "offline", "checks": checks}
    _check(checks, "netuid", live.get("netuid") == EXPECTED["netuid"],
           live.get("netuid"))
    _check(checks, "network", live.get("network") == "test",
           live.get("network"))
    _check(checks, "latest_round_is_live013",
           live.get("round_id") == EXPECTED["latest_round"],
           live.get("round_id"))
    _check(checks, "signer_is_validator_uid0",
           live.get("signer_hotkey") == EXPECTED["hotkeys"][0])
    for mechid in (0, 1):
        weights = live.get(f"weights_mechid_{mechid}") or {}
        total = sum(float(v) for v in weights.values())
        _check(checks, f"mechid_{mechid}_weights_sum_1",
               abs(total - 1.0) < 1e-9, total)
        ext = (live.get("extrinsics") or {}).get(f"mechid_{mechid}", "")
        _check(checks, f"mechid_{mechid}_extrinsic_format",
               bool(EXTRINSIC_RE.match(str(ext))), ext)
        _check(checks, f"mechid_{mechid}_extrinsic_is_latest_captured",
               ext == EXPECTED["latest_extrinsics"][f"mechid_{mechid}"],
               ext)
    _check(checks, "red_uid2_bounty_weight_positive",
           float((live.get("weights_mechid_1") or {}).get("2", 0)) > 0)
    _check(checks, "red_bounty_payable_0_02",
           abs(float(live.get("bounty_payable_mechid_1_uid_2", 0))
               - 0.02) < 1e-12,
           live.get("bounty_payable_mechid_1_uid_2"))
    _check(checks, "slash_collected_0_025",
           abs(float(live.get("slash_collected", 0)) - 0.025) < 1e-12,
           live.get("slash_collected"))
    _check(checks, "no_errors", live.get("errors") == [])
    _check(checks, "receipt_hash_format",
           bool(re.fullmatch(r"[0-9a-f]{64}",
                             str(live.get("receipt_hash", "")))))
    # Retained live011 revealed proof (clean Blue round).
    for mechid in (0, 1):
        ext = (live011.get("extrinsics") or {}).get(
            f"mechid_{mechid}", "")
        _check(checks, f"live011_mechid_{mechid}_extrinsic_retained",
               ext == EXPECTED["live011_extrinsics"][f"mechid_{mechid}"],
               ext)
    revealed = (live011.get("revealed_weights_mechid_0") or {})
    _check(checks, "live011_revealed_uid1_weight_retained",
           abs(float(revealed.get("1", 0))
               - EXPECTED["live011_revealed_uid1"]) < 1e-15,
           revealed.get("1"))
    _check(checks, "blue_uid1_weight_positive",
           float((live011.get("weights_mechid_0") or {}).get("1", 0)) > 0)
    ok = all(c["ok"] for c in checks if c["required"])
    return {"status": "pass" if ok else "fail", "mode": "offline",
            "netuid": EXPECTED["netuid"],
            "latest_round": EXPECTED["latest_round"], "checks": checks,
            "explorer": {
                k: f"https://testnet.taostats.io/extrinsic/{v}"
                for k, v in EXPECTED["latest_extrinsics"].items()},
            "explorer_live011_revealed": {
                k: f"https://testnet.taostats.io/extrinsic/{v}"
                for k, v in EXPECTED["live011_extrinsics"].items()}}

def _as_int(value):
    try:
        return int(str(value).strip())
    except Exception:
        return None


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def _parse_axon_endpoint(value):
    """Return 'ip:port' for advertised axons, else None.

    SDK shapes seen in the wild:
    - Metagraph.neurons[i].axon == '13.60.95.31:8091' or None
      (current bittensor SDK; there is no Metagraph.axons)
    - Metagraph.axons[i] object/dict with .ip/.port (older SDK)
    - plain 'ip:port' / 'http://ip:port' strings
    """
    if value is None:
        return None
    if isinstance(value, dict):
        ip = value.get("ip") or value.get("host") or ""
        port = _as_int(value.get("port")) or 0
    elif isinstance(value, str):
        text = value.strip().rstrip("/")
        for prefix in ("http://", "https://"):
            if text.startswith(prefix):
                text = text[len(prefix):]
        text = text.split("/")[0]
        if text.startswith("[") and "]:" in text:
            ip, _, port_text = text[1:].partition("]:")
        elif ":" in text:
            ip, _, port_text = text.rpartition(":")
        else:
            return None
        port = _as_int(port_text) or 0
    else:
        ip = str(getattr(value, "ip", "") or "")
        port = _as_int(getattr(value, "port", 0)) or 0
        if not ip:
            # Object whose str() is the endpoint, e.g. AxonInfo.
            return _parse_axon_endpoint(str(value)) if ":" in str(value) else None
    ip = str(ip).strip()
    if not ip or ip in ("0.0.0.0", "::", "[::]") or port <= 0:
        return None
    return f"{ip}:{port}"


def axon_endpoint(meta, uid):
    """Advertised endpoint for uid from either SDK metagraph shape."""
    neurons = list(getattr(meta, "neurons", []) or [])
    for neuron in neurons:
        if _as_int(getattr(neuron, "uid", None)) == uid:
            return _parse_axon_endpoint(getattr(neuron, "axon", None))
    if uid < len(neurons):
        return _parse_axon_endpoint(getattr(neurons[uid], "axon", None))
    axons = list(getattr(meta, "axons", []) or [])
    if uid < len(axons):
        return _parse_axon_endpoint(axons[uid])
    return None


def verify_live(require_axons: bool = False,
                require_applied: bool = False) -> dict:
    report = verify_offline()
    checks = report["checks"]
    try:
        import bittensor as bt
    except ImportError:
        _check(checks, "bittensor_installed", False,
               "pip install -r requirements-chain.txt")
        report["status"] = "fail"
        report["mode"] = "live"
        return report
    from neurons.chain import (read_current_block, read_metagraph,
                               read_optional)
    try:
        sub = (getattr(bt, "Subtensor", None)
               or getattr(bt, "subtensor"))(network="test")
        report["block"] = read_current_block(sub)
        meta = read_metagraph(sub, EXPECTED["netuid"])
        hotkeys = [str(h) for h in (getattr(meta, "hotkeys", []) or [])]
        for uid, expected in EXPECTED["hotkeys"].items():
            got = hotkeys[uid] if uid < len(hotkeys) else None
            _check(checks, f"uid{uid}_hotkey", got == expected, got)
            endpoint = axon_endpoint(meta, uid)
            _check(checks, f"uid{uid}_axon_advertised",
                   endpoint is not None, endpoint or "none",
                   required=require_axons and uid in (1, 2))
        identity = read_optional(sub, "subnet_identity",
                                 EXPECTED["netuid"])
        _check(checks, "subnet_identity_mentions_samerows",
               identity is not None
               and "samerows" in str(identity).lower(),
               identity, required=False)
        mech = _as_int(read_optional(sub, "mechanism_count",
                                     EXPECTED["netuid"]))
        _check(checks, "mechanism_count_2", mech == 2, mech)
        reveal = read_optional(sub, "commit_reveal_enabled",
                               EXPECTED["netuid"])
        _check(checks, "commit_reveal_enabled",
               reveal is not None and _as_bool(reveal), reveal)
        for mechid in (0, 1):
            weights = read_optional(sub, f"weights_mechid_{mechid}",
                                    EXPECTED["netuid"])
            exposed = weights is not None and str(weights) not in (
                "", "{}", "[]", "None")
            _check(checks, f"revealed_weights_mechid_{mechid}_exposed",
                   exposed, weights,
                   required=require_applied and mechid == 0)
            if exposed:
                report[f"revealed_weights_mechid_{mechid}"] = str(
                    weights)[:500]
    except Exception as exc:
        _check(checks, "live_chain_read", False, exc)
    report["mode"] = "live"
    report["status"] = ("pass" if all(
        c["ok"] for c in checks if c["required"]) else "fail")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true",
                        help="receipt/summary checks only, no network")
    parser.add_argument("--require-applied", action="store_true",
                        help="fail unless revealed mechid 0 weights "
                             "are readable from chain")
    parser.add_argument("--require-axons", action="store_true",
                        help="fail unless UID 1 and UID 2 advertise "
                             "public axon endpoints")
    args = parser.parse_args()
    report = (verify_offline() if args.offline else
              verify_live(require_axons=args.require_axons,
                          require_applied=args.require_applied))
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
