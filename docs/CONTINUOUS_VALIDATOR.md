# Continuous validator: safe design (30 Dec 2026)

## What runs unattended on EC2
`scripts/public_validator.py` on a systemd timer (6h): one dry-run
round, isolated dry ledger/state/receipts, appends
`public_round_log.jsonl` + `latest.json`. Failures logged, never
hidden. Every entry labelled `mode=dry-run-public`,
`chain_weights_submitted=false`.

## Safety gates in code
- `--live` refused. `SAMEROWS_DRY_RUN=false` refused.
- Wallet env vars present: refuse to start. No wallet keys on EC2,
  no chain signing from EC2, signer forced None.
- Dry ledger/state separate from live validator ledger: scheduled
  rounds cannot consume holdback or mutate live receipts.
- Lock file prevents overlapping rounds; log capped at 500 entries.

## Honest limit
Public miners require btauth/1 requests signed by an allowlisted
validator hotkey (`SAMEROWS_REQUIRE_AUTH=true`). An unsigned EC2
scheduler cannot drive them; rounds log auth errors until either
(a) miners accept a dedicated dry-run-only auth identity with no
chain permit/funds, or (b) signed rounds run from the operator PC.
Live weight submission stays PC-only:
`scripts/run_live_round.py --live` with wallet on PC.

## What this proves / does not prove
Proves: scheduler alive, round mechanism runs on schedule, public
timestamped log with receipt hashes, failures visible.
Does not prove: continuous chain weights, independent miners.
Next proof step remains named independent Blue+Red miners and a
PC-signed live round referencing the public log.
