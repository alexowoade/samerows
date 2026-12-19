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
        discovered = [m for m in reader.miners() if m.endpoint]
        if not blue_miners:
            blue_miners = discovered
        if not red_miners:
            red_miners = discovered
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

    loop = ValidatorLoop(
        chain=ChainAdapter.from_env(), dry_run=dry_run,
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
