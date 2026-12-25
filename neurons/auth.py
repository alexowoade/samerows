"""btauth/1 hotkey request authentication.

Every validator<->miner request is signed by the sender's Bittensor
hotkey (sr25519) over a canonical message binding method, path,
timestamp, nonce and body hash:

    btauth/1
    <METHOD>
    <path>
    <timestamp_ns>
    <nonce>
    <sha256(body) hex>

Headers: x-samerows-auth: btauth/1, x-samerows-hotkey: <ss58>,
x-samerows-timestamp-ns, x-samerows-nonce, x-samerows-signature (hex).

Verification checks the timestamp inside a replay window, the nonce
has not been seen for that hotkey inside the window, and the sr25519
signature against the claimed hotkey. A valid signature alone is not
authorization: miner endpoints additionally require the hotkey to be
a validator (permit allowlist / checker), because any random keypair
could otherwise call /reveal, steal a Blue answer before reveal and
delete the stored commit. Reveal is also bound to the hotkey that
requested the commit. The verifier is injectable so
tests run without chain packages; production verification uses
substrate-interface (bundled with bittensor, requirements-chain.txt)
Keypair(ss58_address=hotkey).verify(...). Signing likewise wraps a
substrate/bittensor keypair object; no key material is read here.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections.abc import Callable, Mapping

AUTH_SCHEME = "btauth/1"
HEADER_AUTH = "x-samerows-auth"
HEADER_HOTKEY = "x-samerows-hotkey"
HEADER_TIMESTAMP = "x-samerows-timestamp-ns"
HEADER_NONCE = "x-samerows-nonce"
HEADER_SIGNATURE = "x-samerows-signature"
DEFAULT_WINDOW_NS = 60 * 1_000_000_000  # 60 seconds


class AuthError(Exception):
    """Authentication failed; message is a stable reason code."""


def canonical_message(method: str, path: str, timestamp_ns: int,
                      nonce: str, body: bytes) -> bytes:
    body_hash = hashlib.sha256(body or b"").hexdigest()
    return "\n".join([AUTH_SCHEME, method.upper(), path,
                      str(int(timestamp_ns)), nonce, body_hash]).encode()


class KeypairSigner:
    """Signer wrapping a substrate-interface / bittensor keypair.

    The keypair object must expose ss58_address and sign(bytes)->bytes
    (substrateinterface.Keypair and bittensor wallet hotkeys both do).
    """

    def __init__(self, keypair):
        self.keypair = keypair

    @property
    def hotkey(self) -> str:
        return str(self.keypair.ss58_address)

    def sign(self, message: bytes) -> bytes:
        return bytes(self.keypair.sign(message))


def generate_keypair():
    """Fresh sr25519 keypair via substrate-interface (chain extra).

    Raises RuntimeError with install guidance when the optional chain
    dependency is absent; never fabricates a key.
    """
    try:
        from substrateinterface import Keypair
    except ImportError as exc:
        raise RuntimeError(
            "sr25519 keypair generation needs substrate-interface "
            "(pip install -r requirements-chain.txt)") from exc
    return Keypair.create_from_mnemonic(Keypair.generate_mnemonic())


def sr25519_verifier(hotkey: str, message: bytes, signature: bytes) -> bool:
    """Verify an sr25519 signature against an ss58 hotkey address."""
    try:
        from substrateinterface import Keypair
    except ImportError as exc:
        raise RuntimeError(
            "sr25519 verification needs substrate-interface "
            "(pip install -r requirements-chain.txt)") from exc
    try:
        return bool(Keypair(ss58_address=hotkey).verify(message, signature))
    except Exception:
        return False


class HmacTestSigner:
    """Deterministic test-only signer (NOT sr25519, never for chain).

    Exists so header/replay/middleware logic is fully tested in the
    core environment without chain packages. Its hotkey label is
    prefixed test: so it can never be confused with an ss58 address.
    """

    def __init__(self, secret: bytes, label: str = "miner"):
        self._secret = secret
        self.hotkey = f"test:{label}"

    def sign(self, message: bytes) -> bytes:
        return hmac.new(self._secret, message, hashlib.sha256).digest()

    def verifier(self) -> Callable[[str, bytes, bytes], bool]:
        def verify(hotkey: str, message: bytes, signature: bytes) -> bool:
            return hotkey == self.hotkey and hmac.compare_digest(
                signature, self.sign(message))
        return verify


def sign_headers(signer, method: str, path: str, body: bytes = b"",
                 timestamp_ns: int | None = None,
                 nonce: str | None = None) -> dict[str, str]:
    """btauth/1 headers for one request, signed by `signer`."""
    ts = int(timestamp_ns if timestamp_ns is not None else time.time_ns())
    nonce = nonce or secrets.token_hex(16)
    message = canonical_message(method, path, ts, nonce, body)
    return {
        HEADER_AUTH: AUTH_SCHEME,
        HEADER_HOTKEY: signer.hotkey,
        HEADER_TIMESTAMP: str(ts),
        HEADER_NONCE: nonce,
        HEADER_SIGNATURE: signer.sign(message).hex(),
    }


class ReplayCache:
    """Seen (hotkey, nonce) pairs inside the replay window."""

    def __init__(self, window_ns: int = DEFAULT_WINDOW_NS):
        self.window_ns = window_ns
        self._seen: dict[tuple[str, str], int] = {}

    def check_and_record(self, hotkey: str, nonce: str,
                         timestamp_ns: int, now_ns: int) -> None:
        cutoff = now_ns - self.window_ns
        self._seen = {k: ts for k, ts in self._seen.items() if ts > cutoff}
        key = (hotkey, nonce)
        if key in self._seen:
            raise AuthError("replayed_nonce")
        self._seen[key] = timestamp_ns


def verify_headers(headers: Mapping[str, str], method: str, path: str,
                   body: bytes,
                   verifier: Callable[[str, bytes, bytes], bool],
                   now_ns: int | None = None,
                   window_ns: int = DEFAULT_WINDOW_NS,
                   replay_cache: ReplayCache | None = None) -> str:
    """Return the authenticated hotkey or raise AuthError(reason)."""
    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    if lowered.get(HEADER_AUTH) != AUTH_SCHEME:
        raise AuthError("missing_or_bad_auth_scheme")
    hotkey = lowered.get(HEADER_HOTKEY, "")
    nonce = lowered.get(HEADER_NONCE, "")
    if not hotkey or not nonce:
        raise AuthError("missing_hotkey_or_nonce")
    try:
        timestamp_ns = int(lowered.get(HEADER_TIMESTAMP, ""))
        signature = bytes.fromhex(lowered.get(HEADER_SIGNATURE, ""))
    except ValueError:
        raise AuthError("malformed_timestamp_or_signature") from None
    now = int(now_ns if now_ns is not None else time.time_ns())
    if abs(now - timestamp_ns) > window_ns:
        raise AuthError("timestamp_outside_replay_window")
    message = canonical_message(method, path, timestamp_ns, nonce, body)
    if not verifier(hotkey, message, signature):
        raise AuthError("bad_signature")
    if replay_cache is not None:
        replay_cache.check_and_record(hotkey, nonce, timestamp_ns, now)
    return hotkey


def add_auth_middleware(app, verifier, exempt_paths=("/health",),
                        window_ns: int = DEFAULT_WINDOW_NS,
                        authorized_hotkeys=None,
                        permit_checker=None) -> ReplayCache:
    """Attach btauth/1 verification to a FastAPI/Starlette app.

    Every non-exempt request must carry valid signed headers; the
    authenticated hotkey lands on request.state.hotkey. When
    authorized_hotkeys (set of validator-permit hotkeys) or
    permit_checker (callable hotkey -> bool, from metagraph state)
    is supplied, a validly signed request from any other hotkey is
    rejected 403: signature proves identity, permit proves the
    caller may drive commits/reveals. Returns the replay cache so
    operators/tests can inspect it.
    """
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse

    replay_cache = ReplayCache(window_ns)
    exempt = set(exempt_paths)

    async def dispatch(request, call_next):
        if request.url.path in exempt:
            return await call_next(request)
        body = await request.body()
        try:
            hotkey = verify_headers(
                request.headers, request.method, request.url.path, body,
                verifier, window_ns=window_ns, replay_cache=replay_cache)
        except AuthError as exc:
            return JSONResponse(status_code=401,
                                content={"error": f"auth_failed: {exc}"})
        if authorized_hotkeys is not None \
                and hotkey not in authorized_hotkeys:
            return JSONResponse(
                status_code=403,
                content={"error": "auth_failed: validator_permit_required"})
        if permit_checker is not None and not permit_checker(hotkey):
            return JSONResponse(
                status_code=403,
                content={"error": "auth_failed: validator_permit_required"})
        request.state.hotkey = hotkey
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=dispatch)
    return replay_cache


def authorized_hotkeys_from_env(env_var: str = "SAMEROWS_VALIDATOR_HOTKEYS"):
    """Validator hotkey allowlist from env, or None when unset.

    Comma/whitespace separated ss58 hotkeys with validator permit on
    the subnet. Operators set this from metagraph state; miners must
    never accept a self-reported permit claim.
    """
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return None
    return {h.strip() for h in raw.replace(",", " ").split() if h.strip()}
