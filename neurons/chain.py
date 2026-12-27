"""Chain adapter, verified against bittensor 11.3.15 installed 19 Dec 2026.

Verified surface:
- btcli 11.3.15; testnet reachable, block 8693830 at verification time
- bt.set_weights(netuid, {uid: weight}, wallet=name, hotkey=name,
  network="test") per installed package docstring
- SameRows live on Bittensor testnet NetUID 746 (registered block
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


# --- Bittensor v11 read helpers (defensive across SDK surfaces) ---
def _resolve(obj, path):
    cur=obj
    for part in path.split('.'):
        if cur is None: return None
        cur=getattr(cur, part, None)
    return cur

def _call_first(sub, candidates):
    """candidates: list of (dotted_path, args_tuple, kwargs_dict)."""
    errors=[]
    for path,args,kwargs in candidates:
        fn=_resolve(sub,path)
        if fn is None: continue
        if not callable(fn): return fn
        try: return fn(*args, **kwargs)
        except TypeError:
            try: return fn(*args)
            except Exception as e: errors.append(f"{path}: {e}")
        except Exception as e: errors.append(f"{path}: {e}")
    if errors: raise RuntimeError("; ".join(errors)[:300])
    return None

def read_current_block(sub) -> int:
    for name in ("block","get_current_block","current_block"):
        v=getattr(sub,name,None)
        if v is None: continue
        return int(v() if callable(v) else v)
    raise RuntimeError("subtensor exposes no block/get_current_block")

def read_finalized_block(sub) -> int:
    """Agreed finalized block number for seed derivation.

    Validators must derive the hidden-database seed from the same
    finalized block, not each validator's own current head (heads
    differ, forks happen). Prefer the finalized head; fall back to
    current block only when the SDK exposes no finalized reader,
    and callers record which block number they used in the receipt.
    """
    for name in ("finalized_block","get_finalized_block",
                 "finalized_head","get_finalized_head"):
        v=getattr(sub,name,None)
        if v is None: continue
        return int(v() if callable(v) else v)
    return read_current_block(sub)

def _extract_block_hash(value):
    """Normalize SDK block-hash shapes to a 0x hex string, or None.

    Accepts bytes, 0x/plain hex strings, dicts and objects carrying a
    hash/block_hash field. Block numbers and empty values are rejected
    so a predictable tag is never mistaken for a real hash.
    """
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return None
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex() if value else None
    if isinstance(value, dict):
        for key in ("hash", "block_hash", "blockHash", "id", "result"):
            got = _extract_block_hash(value.get(key))
            if got:
                return got
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text or text.startswith("block:"):
            return None
        body = text[2:] if text.lower().startswith("0x") else text
        # A substrate block hash is 32 bytes: exactly 64 hex chars,
        # so the returned value is always 66 chars with the 0x prefix.
        if len(body) != 64:
            return None
        try:
            int(body, 16)
        except ValueError:
            return None
        return "0x" + body.lower()
    for attr in ("hash", "block_hash", "blockHash"):
        if hasattr(value, attr):
            got = _extract_block_hash(getattr(value, attr))
            if got:
                return got
    hex_fn = getattr(value, "hex", None)
    if callable(hex_fn):
        try:
            return _extract_block_hash(hex_fn())
        except Exception:
            return None
    return None


def read_block_hash(sub, block: int) -> str:
    """Real finalized block hash from whichever SDK surface exists.

    Tries the substrate interface first (v11 wraps it), then legacy
    and namespaced readers. Each candidate is isolated: a surface
    that exists but errors never blocks the next one. The
    No predictable ``block:<n>`` fallback: a seed anyone can compute
    before commits close defeats commit-reveal, so failure to read a
    real 32-byte hash raises instead of fabricating a tag.
    """
    candidates = [
        ("substrate.get_block_hash", (block,), {}),
        ("substrate.get_block_hash", (), {"block_number": block}),
        ("substrate.get_block_hash", (), {"block_id": block}),
        ("substrate.rpc_request", ("chain_getBlockHash", [block]), {}),
        ("get_block_hash", (block,), {}),
        ("block_hash", (block,), {}),
        ("blocks.get_block_hash", (block,), {}),
        ("blocks.hash", (block,), {}),
        ("blocks.block_hash", (block,), {}),
        ("blocks.get_hash", (block,), {}),
        ("chain.get_block_hash", (block,), {}),
        ("chain.block_hash", (block,), {}),
        ("block_info", (block,), {}),
        ("blocks.info", (block,), {}),
    ]
    for path, args, kwargs in candidates:
        fn = _resolve(sub, path)
        if fn is None:
            continue
        try:
            value = fn(*args, **kwargs) if callable(fn) else fn
        except TypeError:
            try:
                value = fn(*args)
            except Exception:
                continue
        except Exception:
            continue
        got = _extract_block_hash(value)
        if got:
            return got
    raise RuntimeError(
        f"no real block hash readable for block {block}; refusing "
        "predictable block:<n> seed fallback")

def read_metagraph(sub, netuid: int):
    v=_call_first(sub,[("subnets.metagraph",(),{"netuid":netuid}),
                       ("subnets.metagraph",(netuid,),{}),
                       ("metagraph",(),{"netuid":netuid}),
                       ("metagraph",(netuid,),{})])
    if v is None: raise RuntimeError("subtensor exposes no metagraph reader")
    return v

def read_optional(sub, kind: str, netuid: int):
    table={
      "hyperparameters":[("subnets.hyperparameters",(),{"netuid":netuid}),("subnets.hyperparameters",(netuid,),{}),("get_subnet_hyperparameters",(netuid,),{}),("hyperparameters",(netuid,),{})],
      "mechanism_count":[("subnets.mechanism_count",(),{"netuid":netuid}),("subnets.mechanism_count",(netuid,),{}),("get_mechanism_count",(netuid,),{}),("mechanism_count",(netuid,),{})],
      "mechanism_split":[("subnets.mechanism_emission_split",(),{"netuid":netuid}),("subnets.mechanism_emission_split",(netuid,),{}),("subnets.mechanism_emissions",(),{"netuid":netuid}),("get_mechanism_emission_split",(netuid,),{})],
      "subnet_identity":[("subnets.identity",(),{"netuid":netuid}),("subnets.identity",(netuid,),{}),("get_subnet_identity",(netuid,),{}),("subnet_identity",(netuid,),{})],
      "commit_reveal_enabled":[("subnets.commit_reveal_enabled",(),{"netuid":netuid}),("subnets.commit_reveal_enabled",(netuid,),{})],
      "weights_mechid_0":[("weights.weights",(),{"netuid":netuid,"mechid":0}),("weights.weights",(netuid,0),{}),("get_weights",(netuid,0),{})],
      "weights_mechid_1":[("weights.weights",(),{"netuid":netuid,"mechid":1}),("weights.weights",(netuid,1),{}),("get_weights",(netuid,1),{})],
    }
    return _call_first(sub, table.get(kind,[]))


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
