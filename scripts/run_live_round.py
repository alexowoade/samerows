"""Run one validator round against NetUID 746 miners.

Dry-run by default: weights are computed and receipted, nothing is
submitted on chain. Live weight submission requires BOTH --live on
the command line AND SAMEROWS_DRY_RUN=false in the environment, so
neither alone can move chain state.

Miner endpoints come from --blue/--red uid@endpoint flags (repeatable)
or, with --discover, from the live metagraph axons.

Task selection: default is the static demo task (customers/orders),
unchanged. --rotate (optionally --task-seed N; passing --task-seed
alone also enables rotation) selects a seeded task from
samerows.task_bank with per-seed randomized identifiers/constants.
The task name/seed are printed to stderr only, deliberately NOT added
to the printed receipt: ValidatorLoop hashes the receipt before
returning it, so fields added post-hoc would break receipt_hash
recomputation (scripts/verify_receipt.py). Canonical rotated
derivation: ValidatorLoop invokes task.hidden_databases(seed) via
hidden_database_factory strictly AFTER BLUE_COMMIT closes, with
seed = derive_seed(post-commit block hash, round_id), so rotated
rounds work with --discover's post-commit provider and miners
cannot pre-fit hidden databases. scripts/verify_receipt.py
--reexecute --task <name> --task-seed N re-derives identically.

Example (dry-run, local miners):
  python scripts/run_live_round.py --blue 1@http://127.0.0.1:8091 \
      --red 2@http://127.0.0.1:8091 --round-id demo1
  python scripts/run_live_round.py --blue 1@http://127.0.0.1:8091 \
      --red 2@http://127.0.0.1:8091 --round-id rot1 \
      --rotate --task-seed 7 --block-hash 0xabc123
"""
import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from neurons.chain import ChainAdapter, env_config
from neurons.validator_loop import (LiveChainReader, MinerInfo,
                                    ValidatorLoop, derive_seed,
                                    is_real_block_hash)
from samerows.sandbox import duckdb_pin_error
from samerows.task_bank import rotate_task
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
                          else found.clean_rounds),
            validator_permit=(miner.validator_permit
                              or found.validator_permit)))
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
                        help="post-commit finalized block hash (64 hex); "
                             "required for --live unless --discover "
                             "reads it after Blue commits")
    parser.add_argument("--block-number", type=int, default=None,
                        help="agreed finalized block number; with "
                             "--discover its hash is read after Blue "
                             "commits, so every validator derives the "
                             "same seed")
    parser.add_argument("--live", action="store_true",
                        help="submit weights on chain (also requires "
                             "SAMEROWS_DRY_RUN=false)")
    parser.add_argument("--ledger", default="validator_ledger.json")
    parser.add_argument("--receipts", default="receipts")
    parser.add_argument("--state", default="validator_state.json")
    parser.add_argument("--screen-standing-best", action="store_true",
                        help="screen standing-best candidates with the "
                             "reference Red engine before ratcheting "
                             "(~20s per round)")
    parser.add_argument("--seed-block-delay", type=int, default=2,
                        help="seed block must be at least this many "
                             "blocks after Blue commits close")
    parser.add_argument("--rotate", action="store_true",
                        help="run a seeded task-bank task instead of "
                             "the static demo task")
    parser.add_argument("--task-seed", type=int, default=None,
                        help="task-bank seed; passing it also enables "
                             "--rotate (default seed 0 with --rotate "
                             "alone)")
    args = parser.parse_args()
    rotate = args.rotate or args.task_seed is not None
    task_seed = args.task_seed if args.task_seed is not None else 0

    pin_error = duckdb_pin_error()
    if pin_error:
        raise SystemExit(pin_error)
    cfg = env_config()
    dry_run = not (args.live and not cfg["dry_run"])
    if args.live and dry_run:
        print("refusing live: SAMEROWS_DRY_RUN is not false; "
              "running dry-run instead", file=sys.stderr)

    blue_miners = _parse_miners(args.blue)
    red_miners = _parse_miners(args.red)
    uid_coldkeys = None
    block_hash = args.block_hash or None
    block_hash_provider = None
    if args.discover:
        reader = LiveChainReader(network=cfg["network"],
                                 netuid=cfg["netuid"])
        discovered_all = reader.miners()
        # Full metagraph ownership, including UIDs with no endpoint
        # and no submission this round (escrow payee resolution).
        uid_coldkeys = {m.uid: m.coldkey for m in discovered_all
                        if m.coldkey}
        discovered = [m for m in discovered_all if m.endpoint]
        # CLI miners keep their endpoint but inherit metagraph
        # hotkey/coldkey identity for debt and binding.
        blue_miners = (_merge_discovered(blue_miners, discovered_all)
                       if blue_miners else discovered)
        red_miners = (_merge_discovered(red_miners, discovered_all)
                      if red_miners else discovered)
        if not block_hash:
            # Fetched by ValidatorLoop only after BLUE_COMMIT closes:
            # agreed finalized block number when given, else the
            # finalized head at that moment.
            if args.block_number is not None:
                # Agreed block: still record commit-close height so
                # the loop can refuse a seed block that predates it.
                def block_hash_provider(_reader=reader,
                                        _n=args.block_number):
                    close_block, _ = _reader.current_block()
                    number, block_hash = _reader.block_hash_at(_n)
                    return {"block_number": number,
                            "block_hash": block_hash,
                            "commit_close_block_number": close_block}
            else:
                def block_hash_provider(_reader=reader,
                                        _delay=args.seed_block_delay):
                    # Record finalized height at commit close, then
                    # wait for a seed block at close+delay so its
                    # hash did not exist when Blue committed.
                    import time as _time
                    close_block, _ = _reader.current_block()
                    target = close_block + max(0, _delay)
                    deadline = _time.monotonic() + 300
                    while True:
                        number, block_hash = _reader.current_block()
                        if number >= target:
                            return {
                                "block_number": number,
                                "block_hash": block_hash,
                                "commit_close_block_number": close_block}
                        if _time.monotonic() > deadline:
                            raise SystemExit(
                                "timed out waiting for seed block "
                                f"{target} (finalized head {number})")
                        _time.sleep(6)
    if not dry_run and not args.discover:
        raise SystemExit(
            "refusing live round without --discover: CLI-only miners "
            "have no metagraph coldkey identity, so coldkey debt cap "
            "and burn-in are bypassed. Pass --discover (CLI endpoints "
            "still win; identity is merged from the metagraph).")
    if not dry_run and args.block_hash:
        raise SystemExit(
            "refusing live round with a supplied --block-hash: a hash "
            "known before Blue commits close makes hidden databases "
            "pre-fittable. Use --discover so the seed block is read "
            "after commits close.")
    if not dry_run and not is_real_block_hash(block_hash) \
            and block_hash_provider is None:
        raise SystemExit(
            "refusing live round without a real finalized block hash: "
            "pass --discover (hash read after Blue commits) or "
            "--block-hash <64-hex finalized hash>. A placeholder seed "
            "is predictable and must never submit weights.")
    if block_hash and not is_real_block_hash(block_hash) and not dry_run:
        raise SystemExit(
            f"refusing live round: --block-hash is not a real "
            f"32-byte hash: {block_hash!r}")
    if not block_hash and block_hash_provider is None:
        block_hash = f"local-dry-run-{args.round_id}"
        print("no block hash supplied; using local placeholder seed "
              "(dry-run only, not chain evidence)", file=sys.stderr)
    if not blue_miners:
        raise SystemExit("no Blue miners: pass --blue uid@endpoint "
                         "or --discover")

    # Task selection (see module docstring): task identity goes to
    # stderr only, never into the hashed receipt.
    original_sql, ddl, allowed_tables = ORIGINAL_SQL, DDL, ALLOWED_TABLES
    hidden_database_factory = None
    if rotate:
        task = rotate_task(task_seed)
        original_sql = task.original_sql
        ddl = list(task.ddl)
        allowed_tables = set(task.allowed_tables)
        # Canonical: loop calls this post-commit with the seed.
        hidden_database_factory = (
            lambda seed, _t=task: _t.hidden_databases(data_seed=seed))
        print(f"task: {task.name} task_seed={task_seed} "
              f"pattern={task.pattern} "
              f"allowed_tables={sorted(allowed_tables)}",
              file=sys.stderr)
    else:
        print("task: demo (static customers/orders)", file=sys.stderr)

    chain = ChainAdapter.from_env()
    loop = ValidatorLoop(
        chain=chain, dry_run=dry_run, signer=_resolve_signer(chain),
        ledger_path=args.ledger, receipts_dir=args.receipts,
        state_path=args.state,
        screen_standing_best=args.screen_standing_best,
        seed_block_delay=args.seed_block_delay)
    receipt = loop.run_round(
        args.round_id, original_sql, ddl, allowed_tables,
        blue_miners, red_miners, block_hash=block_hash,
        hidden_database_factory=hidden_database_factory,
        block_hash_provider=block_hash_provider,
        uid_coldkeys=uid_coldkeys)
    print(json.dumps(receipt, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
