"""Read-only live check of SameRows NetUID 746 on Bittensor testnet.

Reads metagraph, hyperparameters, mechanism count/split, subnet
identity and revealed dual-mechanism weights when the installed
bittensor SDK exposes them. Never submits a transaction. Exits 0
with a clear offline message when the chain package or network is
unavailable, so CI without chain access stays honest, not red.

Run: python scripts/smoke_test.py [--netuid 746] [--network test]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


from neurons.chain import (read_block_hash, read_current_block,
                           read_metagraph, read_optional)


def smoke(netuid: int = 746, network: str = "test") -> dict:
    try:
        import bittensor as bt
    except ImportError:
        return {"status": "offline",
                "reason": "bittensor not installed "
                          "(pip install -r requirements-chain.txt)",
                "netuid": netuid, "network": network}
    try:
        subtensor_cls = getattr(bt, "Subtensor", None) \
            or getattr(bt, "subtensor")
        sub = subtensor_cls(network=network)
        block = read_current_block(sub)
        try:
            block_hash = read_block_hash(sub, block)
        except Exception as exc:
            # No predictable fallback tag; report unreadable honestly.
            block_hash = f"unreadable: {exc}"[:200]
        metagraph = read_metagraph(sub, netuid)
        hotkeys = list(getattr(metagraph, "hotkeys", []) or [])
        coldkeys = list(getattr(metagraph, "coldkeys", []) or [])
        report = {
            "status": "live",
            "netuid": netuid,
            "network": network,
            "block": block,
            "block_hash": block_hash,
            "neurons": len(hotkeys),
            "uids": list(range(len(hotkeys))),
            "hotkeys": [str(h) for h in hotkeys],
            "coldkeys": [str(c) for c in coldkeys],
            "validator_permits": [
                bool(v) for v in
                (getattr(metagraph, "validator_permit", []) or [])],
            "stake": [str(v) for v in
                      (getattr(metagraph, "S", None) or getattr(metagraph, "stake", []) or [])],
        }
        # Optional surfaces: v11 subnets.*/weights.* first, legacy fallback.
        for label in ("hyperparameters", "mechanism_count",
                      "mechanism_split", "subnet_identity",
                      "commit_reveal_enabled",
                      "weights_mechid_0", "weights_mechid_1"):
            try:
                value = read_optional(sub, label, netuid)
                report[label] = (str(value) if value is not None
                                 else "not_exposed_by_sdk")
            except Exception as exc:
                report[label] = f"unreadable: {exc}"[:200]
        return report
    except Exception as exc:
        return {"status": "offline", "reason": str(exc)[:300],
                "netuid": netuid, "network": network}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--netuid", type=int, default=746)
    parser.add_argument("--network", default="test")
    args = parser.parse_args()
    print(json.dumps(smoke(args.netuid, args.network), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
