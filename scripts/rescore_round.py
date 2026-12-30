#!/usr/bin/env python3
"""Independent rescorer CLI: second-validator attestation.

Re-execute a published round receipt locally (no wallet, no keys,
no chain writes) and emit a hash-sealed attestation JSON that an
independent party can publish, e.g. on a GitHub issue. Compare two
attestations to check independent rescorers agree.

Examples:
  python scripts/rescore_round.py receipts/round_live013.json \
      --label "your-name" --out attestation-live013.json
  python scripts/rescore_round.py --compare a.json b.json

Exit: 0 agree (or attestations agree), 1 disagree,
2 inconclusive / invalid / usage.
See docs/INDEPENDENT_RESCORER.md.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samerows.rescorer import compare_attestations, rescore_receipt

_EXIT = {"agree": 0, "disagree": 1, "inconclusive": 2,
         "invalid": 2}


def _load(path):
    return json.loads(Path(path).read_text())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Independent rescorer attestation")
    parser.add_argument("receipt", nargs="?",
                        help="round receipt JSON to rescore")
    parser.add_argument("--label", default="anonymous",
                        help="rescorer label recorded in the "
                             "attestation (not an identity proof)")
    parser.add_argument("--chain-dir",
                        help="directory of receipts for "
                             "prev_receipt_hash linkage")
    parser.add_argument("--tolerance", type=float, default=1e-9)
    parser.add_argument("--out", help="also write attestation here")
    parser.add_argument("--compare", nargs=2, metavar=("A", "B"),
                        help="compare two attestation JSON files")
    args = parser.parse_args(argv)

    try:
        if args.compare:
            result = compare_attestations(_load(args.compare[0]),
                                          _load(args.compare[1]))
            print(json.dumps(result, indent=2))
            return _EXIT[result["comparison"]]
        if not args.receipt:
            parser.error("receipt required (or --compare A B)")
        chain = None
        if args.chain_dir:
            chain = []
            for path in sorted(Path(args.chain_dir).glob("*.json")):
                try:
                    loaded = _load(str(path))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(loaded, dict) \
                        and loaded.get("receipt_hash"):
                    chain.append(loaded)
        attestation = rescore_receipt(
            _load(args.receipt), label=args.label,
            chain_receipts=chain, tolerance=args.tolerance)
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "inconclusive",
                          "error": f"cannot load input: {exc}"},
                         indent=2))
        return 2
    text = json.dumps(attestation, indent=2, default=str)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")
    return _EXIT[attestation["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
