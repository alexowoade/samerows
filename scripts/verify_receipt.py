"""Verify a SameRows round receipt. JSON report on stdout.

Checks: receipt_hash recomputation (ValidatorLoop construction),
prev_receipt_hash linkage (--prev or --chain-dir), sr25519 signature
vs signer_hotkey (skipped, never passed, when substrateinterface is
absent or the receipt is unsigned/test-signed), seed rederivation
from block_hash+round_id, mechid weight sanity, and opt-in
re-execution.

Re-execution needs inputs the receipt does not embed (original SQL,
DDL, Blue SQL): supply --task demo (static customers/orders task,
hidden DBs regenerated from the receipt seed) or --task <bank schema>
with --task-seed, or --original-sql + --ddl-file, plus repeatable
--blue-sql 'uid:SELECT ...' (plain SQL takes the receipt's first
blue uid). Optional --red-json (list of {uid, target_canonical_hash,
rows_by_table}) and --hidden-db-file (JSON list of setup-statement
lists) for full reproduction. Without enough inputs re-execution
reports not_reexecutable. L1 score/weight comparison is only valid
under the same DuckDB version and hidden databases as the original
round; the report carries the local DuckDB version.

Exit: 0 pass (skips allowed), 1 fail, 2 usage/insufficient data.

Examples:
  python scripts/verify_receipt.py receipts/round_r1.json
  python scripts/verify_receipt.py receipts/round_r2.json \
      --prev receipts/round_r1.json
  python scripts/verify_receipt.py receipts/round_r1.json \
      --reexecute --task demo --blue-sql "1:SELECT ..."
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.receipt_verify import verify_round_receipt
from samerows.task_bank import TASK_NAMES


def _load_json(path: str):
    return json.loads(Path(path).read_text())


def _parse_blue_sql(specs: list[str], receipt: dict) -> list[dict]:
    blues = []
    default_uids = list(receipt.get("blue_uids") or [1])
    for i, spec in enumerate(specs):
        head, sep, rest = spec.partition(":")
        if sep and head.strip().isdigit() and rest.strip():
            uid, sql = int(head), rest.strip()
        else:
            uid = default_uids[i] if i < len(default_uids) else i + 1
            sql = spec
        blues.append({"uid": uid, "sql": sql, "commit_order": i + 1})
    return blues


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", help="receipt JSON file")
    parser.add_argument("--prev", help="previous receipt JSON file "
                                       "for prev_receipt_hash linkage")
    parser.add_argument("--chain-dir",
                        help="directory of receipt JSON files to find "
                             "the previous receipt in")
    parser.add_argument("--reexecute", action="store_true",
                        help="re-run score_round and compare scores/"
                             "weights by L1 diff")
    parser.add_argument("--task", choices=("demo",) + TASK_NAMES,
                        help="task the round ran: demo (static) or a "
                             "task-bank schema")
    parser.add_argument("--task-seed", type=int, default=0,
                        help="task-bank seed (with --task <schema>)")
    parser.add_argument("--original-sql",
                        help="original SQL text (alternative to --task)")
    parser.add_argument("--ddl-file",
                        help="file with CREATE TABLE statements, one "
                             "per line or semicolon-separated")
    parser.add_argument("--allowed-tables",
                        help="comma-separated allowed tables "
                             "(default: derived from DDL)")
    parser.add_argument("--blue-sql", action="append", default=[],
                        help="Blue rewrite, repeatable: 'uid:SELECT "
                             "...' or plain SQL")
    parser.add_argument("--red-json",
                        help="JSON file: list of {uid, "
                             "target_canonical_hash, rows_by_table}")
    parser.add_argument("--hidden-db-file",
                        help="JSON file: list of databases, each a "
                             "list of setup SQL statements")
    parser.add_argument("--tolerance", type=float, default=1e-9,
                        help="max L1 diff for re-execution pass")
    args = parser.parse_args(argv)

    try:
        receipt = _load_json(args.receipt)
        prev = _load_json(args.prev) if args.prev else None
        chain_receipts = None
        if args.chain_dir:
            chain_receipts = []
            for path in sorted(Path(args.chain_dir).glob("*.json")):
                try:
                    loaded = _load_json(str(path))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(loaded, dict) and loaded.get("receipt_hash"):
                    chain_receipts.append(loaded)
        ddl = None
        if args.ddl_file:
            text = Path(args.ddl_file).read_text()
            ddl = [s.strip() for s in text.replace("\n", ";").split(";")
                   if s.strip()]
        red_submissions = _load_json(args.red_json) if args.red_json \
            else None
        hidden_databases = _load_json(args.hidden_db_file) \
            if args.hidden_db_file else None
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "insufficient_data",
                          "error": f"cannot load input: {exc}"},
                         indent=2))
        return 2

    report, exit_code = verify_round_receipt(
        receipt, prev=prev, chain_receipts=chain_receipts,
        reexecute=args.reexecute, task_name=args.task,
        task_seed=args.task_seed, original_sql=args.original_sql,
        ddl=ddl,
        allowed_tables=({t.strip() for t in
                         args.allowed_tables.split(",") if t.strip()}
                        if args.allowed_tables else None),
        blue_submissions=(_parse_blue_sql(args.blue_sql, receipt)
                          if args.blue_sql else None),
        red_submissions=red_submissions,
        hidden_databases=hidden_databases,
        tolerance=args.tolerance)
    print(json.dumps(report, indent=2, default=str))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
