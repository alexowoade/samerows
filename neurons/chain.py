"""Chain adapter, verified against bittensor 11.3.15 installed 19 Dec 2026.

Verified surface:
- btcli 11.3.15; testnet reachable, block 8693830 at verification time
- btcli subnets create-cost --network test returned 1.0 test TAO then
- bt.set_weights(netuid, {uid: weight}, wallet=name, hotkey=name,
  network="test") per installed package docstring
- Subnet activation is `btcli hparams start`, not the older start-call

Safety: dry-run by default. Live weight setting requires netuid set,
dry_run=False explicitly, and network="test" unless allow_mainnet=True
is passed by a human operator. No wallet is created or read here.
"""
from __future__ import annotations


class ChainAdapter:
    def __init__(
        self,
        network: str = "test",
        netuid: int | None = None,
        wallet: str = "samerows_dev",
        hotkey: str = "validator",
        allow_mainnet: bool = False,
    ):
        self.network = network
        self.netuid = netuid
        self.wallet = wallet
        self.hotkey = hotkey
        self.allow_mainnet = allow_mainnet

    def register_subnet(self):
        raise NotImplementedError(
            "subnet registration is a human-run btcli step, see "
            "docs/TESTNET_RUNBOOK.md: btcli subnets create-cost, then "
            "btcli subnets create, then btcli hparams start"
        )

    def set_weights(self, weights: dict[int, float], dry_run: bool = True, mechid: int = 0) -> dict:
        if self.netuid is None:
            raise NotImplementedError(
                "no NetUID configured yet: register the testnet subnet first"
            )
        if self.network != "test" and not self.allow_mainnet:
            raise PermissionError("refusing non-testnet weights without allow_mainnet")
        if mechid not in (0, 1):
            raise ValueError("mechid must be 0 (Blue) or 1 (Red)")
        clean = {int(uid): float(w) for uid, w in weights.items() if w > 0}
        if not clean:
            raise ValueError("no positive weights to set")
        if dry_run:
            return {"dry_run": True, "network": self.network,
                    "netuid": self.netuid, "mechid": mechid, "weights": clean}
        import bittensor as bt  # optional dependency, requirements-chain.txt

        result = bt.set_weights(
            self.netuid, clean, mechid=mechid,
            wallet=self.wallet, hotkey=self.hotkey, network=self.network,
        )
        return {"dry_run": False, "network": self.network,
                "netuid": self.netuid, "mechid": mechid, "weights": clean,
                "result": str(result)}

    def sign_request(self, payload: bytes) -> bytes:
        raise NotImplementedError(
            "btauth/1 signing not yet verified against installed package"
        )
