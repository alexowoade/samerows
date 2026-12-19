"""Chain adapter, verified against bittensor 11.3.15 installed 19 Dec 2026.

Verified surface:
- btcli 11.3.15; testnet reachable, block 8693830 at verification time
- bt.set_weights(netuid, {uid: weight}, wallet=name, hotkey=name,
  network="test") per installed package docstring
- SameRows live on Finney testnet NetUID 746 (registered block
  8696671, activated, mechanism_count=2, identity on chain)

Safety: dry-run by default. Live weight setting requires netuid set,
dry_run=False explicitly, and network="test" unless allow_mainnet=True
is passed by a human operator. No wallet is created here; signing
uses an injected signer or the operator's existing hotkey keypair.
"""
from __future__ import annotations

import os

from neurons.auth import KeypairSigner, sign_headers

DEFAULT_NETUID = 746


def env_config() -> dict:
    """Operator config from environment, safe defaults.

    SAMEROWS_NETUID (746), SAMEROWS_NETWORK (test), SAMEROWS_WALLET,
    SAMEROWS_HOTKEY, SAMEROWS_DRY_RUN (true unless explicitly false).
    """
    return {
        "netuid": int(os.environ.get("SAMEROWS_NETUID", DEFAULT_NETUID)),
        "network": os.environ.get("SAMEROWS_NETWORK", "test"),
        "wallet": os.environ.get("SAMEROWS_WALLET", "samerows_dev"),
        "hotkey": os.environ.get("SAMEROWS_HOTKEY", "validator"),
        "dry_run": os.environ.get("SAMEROWS_DRY_RUN", "true").lower()
        not in ("0", "false", "no"),
    }


class ChainAdapter:
    def __init__(
        self,
        network: str = "test",
        netuid: int | None = DEFAULT_NETUID,
        wallet: str = "samerows_dev",
        hotkey: str = "validator",
        allow_mainnet: bool = False,
        signer=None,
    ):
        self.network = network
        self.netuid = netuid
        self.wallet = wallet
        self.hotkey = hotkey
        self.allow_mainnet = allow_mainnet
        self.signer = signer

    @classmethod
    def from_env(cls, signer=None) -> "ChainAdapter":
        cfg = env_config()
        return cls(network=cfg["network"], netuid=cfg["netuid"],
                   wallet=cfg["wallet"], hotkey=cfg["hotkey"],
                   signer=signer)

    def register_subnet(self):
        raise NotImplementedError(
            "subnet registration is a human-run btcli step, see "
            "docs/TESTNET_RUNBOOK.md: btcli subnets create-cost, then "
            "btcli subnets create, then btcli hparams start"
        )

    def set_weights(self, weights: dict[int, float], dry_run: bool = True, mechid: int = 0) -> dict:
        if self.netuid is None:
            raise ValueError(
                "no NetUID configured: set SAMEROWS_NETUID (live: 746)")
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

    def _resolve_signer(self):
        if self.signer is not None:
            return self.signer
        # Operator hotkey keypair via bittensor wallet (chain extra).
        try:
            import bittensor as bt
        except ImportError as exc:
            raise RuntimeError(
                "signing needs an injected signer or bittensor "
                "(pip install -r requirements-chain.txt)") from exc
        wallet_cls = getattr(bt, "wallet", None) or getattr(bt, "Wallet")
        wallet = wallet_cls(name=self.wallet, hotkey=self.hotkey)
        keypair = wallet.hotkey
        if not hasattr(keypair, "sign"):
            raise RuntimeError(
                "wallet hotkey exposes no sign(); inject a signer "
                "from neurons.auth.KeypairSigner")
        self.signer = KeypairSigner(keypair)
        return self.signer

    def sign_request(self, payload: bytes) -> bytes:
        """sr25519-sign raw payload bytes with the hotkey."""
        return self._resolve_signer().sign(payload)

    def signed_headers(self, method: str, path: str,
                       body: bytes = b"") -> dict[str, str]:
        """btauth/1 headers for a validator->miner request."""
        return sign_headers(self._resolve_signer(), method, path, body)
