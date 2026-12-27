"""Publish a SameRows miner axon endpoint on Bittensor testnet.

ServeAxon only writes ip:port to chain storage, signed by the
registered hotkey. It does not start the miner server and it cannot
advertise a domain or HTTPS URL: validators dial http://ip:port, so
the miner must listen on that public port directly (Caddy/DuckDNS
can front health checks, but cannot replace the axon port).

Dry-run by default. A live publish needs BOTH --live and
SAMEROWS_SERVE_AXON_CONFIRM=netuid746-testnet, mirroring the
two-key rule for live weights. Testnet only. The wallet named here
should hold ONLY the miner hotkey plus the coldkey public key on
the server: never copy a coldkey private key or mnemonic to EC2.

Example (dry-run):
  python scripts/serve_axon.py --wallet miner_blue --hotkey blue \
      --ip 93.184.216.34 --port 8091
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys

CONFIRM = "netuid746-testnet"


def build_plan(wallet: str, hotkey: str, ip: str, port: int,
               netuid: int = 746, network: str = "test") -> dict:
    if network != "test":
        raise ValueError("testnet only: refusing non-test network")
    if netuid != 746:
        raise ValueError("SameRows is NetUID 746")
    addr = ipaddress.ip_address(ip)  # raises on a domain name
    if addr.is_private or addr.is_loopback or addr.is_unspecified:
        raise ValueError("axon ip must be a public address")
    if not 1 <= int(port) <= 65535:
        raise ValueError("port out of range")
    if not wallet or not hotkey:
        raise ValueError("wallet and hotkey names are required")
    return {"netuid": netuid, "network": network, "wallet": wallet,
            "hotkey": hotkey, "ip": str(addr), "port": int(port),
            "endpoint": f"http://{addr}:{int(port)}"}


def publish(plan: dict) -> str:
    """Live publish via the bittensor v11 ServeAxon intent."""
    import bittensor as bt
    from bittensor.wallet import Wallet

    wallet = Wallet(name=plan["wallet"], hotkey=plan["hotkey"])
    intent = bt.ServeAxon(netuid=plan["netuid"], ip=plan["ip"],
                          port=plan["port"])
    sub = bt.Subtensor(network=plan["network"])
    return str(sub.execute(intent, wallet))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wallet", required=True,
                        help="local wallet name holding only the "
                             "miner hotkey (+ coldkey public key)")
    parser.add_argument("--hotkey", required=True)
    parser.add_argument("--ip", required=True,
                        help="public IPv4/IPv6 of the miner host")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--netuid", type=int, default=746)
    parser.add_argument("--network", default="test")
    parser.add_argument("--live", action="store_true",
                        help="publish on chain (also requires "
                             "SAMEROWS_SERVE_AXON_CONFIRM="
                             + CONFIRM + ")")
    args = parser.parse_args()
    try:
        plan = build_plan(args.wallet, args.hotkey, args.ip,
                          args.port, args.netuid, args.network)
    except ValueError as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    if not args.live:
        print(json.dumps({"status": "dry_run", **plan,
                          "note": "nothing published; add --live "
                                  "plus confirm env to publish"},
                         indent=2))
        return 0
    if os.environ.get("SAMEROWS_SERVE_AXON_CONFIRM") != CONFIRM:
        print(json.dumps({"status": "refused",
                          "reason": "set SAMEROWS_SERVE_AXON_CONFIRM="
                                    + CONFIRM}))
        return 2
    print(json.dumps({"status": "published", **plan,
                      "result": publish(plan)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
