"""Continuous public dry-run validator for SameRows (EC2-safe).

Safety contract, enforced in code:
- Dry-run only. SAMEROWS_DRY_RUN=false or --live is refused.
- No wallet material: wallet env vars present -> refuse to start.
  This process never signs chain extrinsics and never sets weights.
- Isolated state/ledger/receipts under --state-dir, never the live
  validator ledger, so scheduled rounds cannot consume holdback.
- Every run appends one JSON line to public_round_log.jsonl and
  rewrites latest.json, including failures. Honest label on every
  entry: mode=dry-run-public, chain_weights_submitted=false.

Known limit: public miners with SAMEROWS_REQUIRE_AUTH=true only
accept requests signed by an allowlisted validator hotkey. An
unsigned EC2 scheduler therefore cannot drive those miners; its
rounds will log the auth errors honestly. Live signed rounds stay
on the operator PC (scripts/run_live_round.py --live).
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WALLET_ENV = ("SAMEROWS_WALLET", "SAMEROWS_HOTKEY", "BT_WALLET",
              "WALLET_NAME", "MNEMONIC", "SEED_PHRASE")


def refuse_unsafe(env) -> None:
    if env.get("SAMEROWS_DRY_RUN", "").lower() == "false":
        raise SystemExit("refused: SAMEROWS_DRY_RUN=false; "
                         "public validator is dry-run only")
    present = [k for k in WALLET_ENV if env.get(k)]
    if present:
        raise SystemExit(f"refused: wallet env present {present}; "
                         "no wallet material on this host")


def summarize(receipt: dict, round_id: str, started: float) -> dict:
    return {
        "round_id": round_id,
        "mode": "dry-run-public",
        "chain_weights_submitted": False,
        "receipt_hash": receipt.get("receipt_hash"),
        "prev_receipt_hash": receipt.get("prev_receipt_hash"),
        "errors": receipt.get("errors", []),
        "blue_scores": receipt.get("blue_scores", {}),
        "red_scores": receipt.get("red_scores", {}),
        "elapsed_s": round(time.time() - started, 3),
        "ts": int(time.time()),
    }


def append_log(state_dir: Path, entry: dict, keep: int = 500) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    log = state_dir / "public_round_log.jsonl"
    lines = log.read_text().splitlines() if log.exists() else []
    lines.append(json.dumps(entry, sort_keys=True))
    log.write_text("\n".join(lines[-keep:]) + "\n")
    (state_dir / "latest.json").write_text(
        json.dumps(entry, indent=2, sort_keys=True))


def run_once(state_dir: Path, blue, red, loop_factory=None) -> dict:
    started = time.time()
    round_id = f"public-{int(started)}"
    lock = state_dir / ".lock"
    state_dir.mkdir(parents=True, exist_ok=True)
    if lock.exists() and time.time() - lock.stat().st_mtime < 900:
        entry = {"round_id": round_id, "mode": "dry-run-public",
                 "chain_weights_submitted": False,
                 "errors": [{"role": "lock", "error": "round in progress"}],
                 "ts": int(started)}
        append_log(state_dir, entry)
        return entry
    lock.write_text(str(os.getpid()))
    try:
        if loop_factory is None:
            from neurons.chain import ChainAdapter
            from neurons.validator_loop import ValidatorLoop
            chain = ChainAdapter(signer=None)
            loop = ValidatorLoop(
                chain=chain, dry_run=True, signer=None,
                ledger_path=state_dir / "dry_ledger.json",
                state_path=state_dir / "dry_state.json",
                receipts_dir=state_dir / "receipts")
        else:
            loop = loop_factory(state_dir)
        from samerows.tasks import ALLOWED_TABLES, DDL, ORIGINAL_SQL
        block_hash = hashlib.sha256(round_id.encode()).hexdigest()
        receipt = loop.run_round(
            round_id, ORIGINAL_SQL, DDL, ALLOWED_TABLES, blue, red,
            block_hash=block_hash)
        entry = summarize(receipt, round_id, started)
    except Exception as exc:  # failure is logged, never hidden
        entry = {"round_id": round_id, "mode": "dry-run-public",
                 "chain_weights_submitted": False,
                 "errors": [{"role": "round", "error": str(exc)[:300]}],
                 "elapsed_s": round(time.time() - started, 3),
                 "ts": int(started)}
    finally:
        lock.unlink(missing_ok=True)
    append_log(state_dir, entry)
    return entry


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state-dir", default="/opt/samerows/public-validator")
    p.add_argument("--blue", action="append", default=[])
    p.add_argument("--red", action="append", default=[])
    p.add_argument("--live", action="store_true",
                   help="refused: kept so misuse fails loudly")
    args = p.parse_args()
    if args.live:
        raise SystemExit("refused: --live; public validator is dry-run only")
    refuse_unsafe(os.environ)
    from neurons.validator_loop import MinerInfo
    parse = lambda specs: [MinerInfo(uid=int(s.split("@")[0]),
                                     endpoint=s.split("@", 1)[1])
                           for s in specs]
    entry = run_once(Path(args.state_dir), parse(args.blue),
                     parse(args.red))
    print(json.dumps(entry, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
