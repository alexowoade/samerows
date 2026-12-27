# Public round log: live011 and live013 (27 Dec 2026)

Replay of the two captured chain rounds after the audit fixes.
Numbers below come from `docs/LIVE_ROUND_011.json` and
`docs/LIVE_ROUND_013.json`; the full signed receipts are published
in the repo (`receipts/round_live011.json`,
`receipts/round_live013.json`) and the receipt hash can be
recomputed from the full receipt. Summaries alone cannot recompute
the hash. Verify everything in one command:

```bash
python scripts/verify_live_testnet.py --offline
python scripts/verify_live_testnet.py --require-applied --require-axons
```

## live011: clean Blue earns (27 Dec 2026)

- Setup: operator Blue miner (UID 1) submits the honest LEFT JOIN
  rewrite; no Red break. DuckDB pinned 1.4.1 on the operator PC.
- Block 8753069, git `5433171`.
- Blue score 0.057069, adjusted 0.029303 after holdback withholding.
- Holdback after: 0.030839 (ledger entry; no bonded tokens moved).
- Mechid 0 weights {UID 1: 0.029303, UID 0 burn: 0.970697},
  extrinsic 8753074-0007. Mechid 1 burn-only {UID 0: 1.0},
  extrinsic 8753077-0006. Timelocked reveal round 35192961.
- Revealed mechid 0 weights read back from chain: UID 1
  0.029298061114155793, UID 0 0.9707019388858442 (u16 rounding).
- Receipt hash
  `b3d818d5d5bf3da183861e5116311122340ed740d31570c58147aa9bdb1ae932`.
- Errors: none.

## live012: honest failure kept in the log (27 Dec 2026)

- Public Red miner on EC2 returned HTTP 500 on `/red/commit`:
  `substrate-interface` was missing on EC2, so the auth verifier
  could not load. Weights burn-only, extrinsics 8753481-0006 /
  8753484-0007, receipt
  `a50fcd50419d4263f03ae9bd539ba21a114605f7a72fda29081c21bf309c5848`.
- Fix: installed substrate-interface 1.9.0 in the EC2 venv,
  restarted miners only, dry round passed, then live013.

## live013: public Red breaks staged buggy Blue (27 Dec 2026)

- Setup: staged buggy Blue on the operator PC (status
  `NOT IN ('open','void')`, counts refunded orders as paid);
  public Red miner on EC2 (13.60.95.31:8092, UID 2) submits the
  counterexample. DuckDB pinned 1.4.1.
- Block 8753646, git `c492331`.
- Blue score -0.025. Slash collected 0.025 from the holdback
  ledger (holdback 0.030839 -> 0.005839).
- Red bounty payable now 0.02 = 0.8 x slash collected, escrowed 0.
- Mechid 0 weights burn-only {UID 0: 1.0}, extrinsic 8753651-0006.
  Mechid 1 weights {UID 2: 0.02, UID 0 burn: 0.98}, extrinsic
  8753654-0006.
- Receipt hash
  `a828ea96849891b95383bb63765353a6c6014bb66f0c8f27f7c4912417a7639d`,
  previous receipt hash is the live012 receipt above (hash chain).
- Errors: none. Bond is a ledger entry; no bonded tokens moved.

## What this log does not prove

Rounds were staged and operator-run; miners are operator-run (see
`docs/INDEPENDENT_MINER_TRIAL.md`). Weights are testnet weights,
not mainnet emission. The realtime judge test on the site is a
dry-run mechanism run and writes nothing to chain; these captured
rounds are the chain proof.
