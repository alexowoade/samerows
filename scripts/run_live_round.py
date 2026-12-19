"""Run one validator round against NetUID 746 miners.

Dry-run by default: weights are computed and receipted, nothing is
submitted on chain. Live weight submission requires BOTH --live on
the command line AND SAMEROWS_DRY_RUN=false in the environment, so
neither alone can move chain state.

Miner endpoints come from --blue/--red uid@endpoint flags (repeatable)
or, with --discover, from the live metagraph axons.

Example (dry-run, local miners):
  python scripts/run_live_round.py --blue 1@http://127.0.0.1:8091 \
      --red 2@http://127.0.0.1:8091 --round-id demo1
"""
import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from neurons.chain import ChainAdapter, env_config
from neurons.validator_loop import LiveChainReader, MinerInfo, ValidatorLoop
from samerows.tasks import ALLOWED_TABLES, DDL, ORIGINAL_SQL


def _parse_miners(specs: list[str]) -> list[MinerInfo]:
    miners = []
    for spec in specs:
        uid, _, endpoint = spec.partition("@")
        if not endpoint:
            raise SystemExit(f"miner spec must be uid@endpoint: {spec}")
        miners.append(MinerInfo(uid=int(uid), endpoint=endpoint))
    return miners


def _merge_discovered(miners: list[MinerInfo],
                      discovered: list[MinerInfo]) -> list[MinerInfo]:
    """Fill hotkey/coldkey on CLI miners from the live metagraph.

    CLI specs carry only uid@endpoint; without this merge coldkey-keyed
    debt and identity binding are bypassed. The CLI endpoint always
    wins (operator may route via localhost), identity fields are only
    filled when empty, and unmatched UIDs pass through unchanged.
    """
    by_uid = {m.uid: m for m in discovered}
    merged = []
    for miner in miners:
        found = by_uid.get(miner.uid)
        if found is None:
            merged.append(miner)
            continue
        merged.append(replace(
            miner,
            hotkey=miner.hotkey or found.hotkey,
            coldkey=miner.coldkey or found.coldkey,
            age_epochs=(miner.age_epochs if miner.age_epochs is not None
                        else found.age_epochs),
            clean_rounds=(miner.clean_rounds
                          if miner.clean_rounds is not None
                          else found.clean_rounds)))
    return merged


def _resolve_signer(chain):
    """Validator hotkey signer when available, else None with a warning.

    Receipts and miner btauth/1 headers are signed whenever the
    operator wallet resolves; a missing chain extra or wallet must
    not block a dry-run round, but the unsigned state is announced,
    never silent.
    """
    try:
        return chain._resolve_signer()
    except Exception as exc:
        print(f"warning: no validator signer ({exc}); receipt will be "
              "unsigned and miner requests will carry no btauth/1 "
              "headers", file=sys.stderr)
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--round-id", default="round1")
    parser.add_argument("--blue", action="append", default=[])
    parser.add_argument("--red", action="append", default=[])
    parser.add_argument("--discover", action="store_true",
                        help="discover miners/block hash from live chain")
    parser.add_argument("--block-hash", default="",
                        help="post-commit finalized block hash; with "
                             "--discover it is read live after commits "
                             "are not possible, so pass the latest "
                             "finalized hash here for local rounds")
    parser.add_argument("--live", action="store_true",
                        help="submit weights on chain (also requires "
                             "SAMEROWS_DRY_RUN=false)")
    parser.add_argument("--ledger", default="validator_ledger.json")
    parser.add_argument("--receipts", default="receipts")
    parser.add_argument("--state", default="validator_state.json")
    args = parser.parse_args()

    cfg = env_config()
    dry_run = not (args.live and not cfg["dry_run"])
    if args.live and dry_run:
        print("refusing live: SAMEROWS_DRY_RUN is not false; "
              "running dry-run instead", file=sys.stderr)

    blue_miners = _parse_miners(args.blue)
    red_miners = _parse_miners(args.red)
    block_hash = args.block_hash or None
    block_hash_provider = None
    if args.discover:
        reader = LiveChainReader(network=cfg["network"],
                                 netuid=cfg["netuid"])
        discovered_all = reader.miners()
        discovered = [m for m in discovered_all if m.endpoint]
        # CLI miners keep their endpoint but inherit metagraph
        # hotkey/coldkey identity for debt and binding.
        blue_miners = (_merge_discovered(blue_miners, discovered_all)
                       if blue_miners else discovered)
        red_miners = (_merge_discovered(red_miners, discovered_all)
                      if red_miners else discovered)
        if not block_hash:
            # Fetched by ValidatorLoop only after BLUE_COMMIT closes.
            block_hash_provider = reader.current_block
    if not block_hash and block_hash_provider is None:
        block_hash = f"local-dry-run-{args.round_id}"
        print("no block hash supplied; using local placeholder seed "
              "(dry-run only, not chain evidence)", file=sys.stderr)
    if not blue_miners:
        raise SystemExit("no Blue miners: pass --blue uid@endpoint "
                         "or --discover")

    chain = ChainAdapter.from_env()
    loop = ValidatorLoop(
        chain=chain, dry_run=dry_run, signer=_resolve_signer(chain),
        ledger_path=args.ledger, receipts_dir=args.receipts,
        state_path=args.state)
    receipt = loop.run_round(
        args.round_id, ORIGINAL_SQL, DDL, ALLOWED_TABLES,
        blue_miners, red_miners, block_hash=block_hash,
        block_hash_provider=block_hash_provider)
    print(json.dumps(receipt, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
