# Independent rescorer: second-validator attestation

SameRows rounds are deterministic: same receipt inputs, same
scores, same weights. That only helps judges if someone other
than the operator actually recomputes them. The rescorer is that
tool. It needs no wallet, no keys, no chain access and no
permission.

## Run it (about a minute)

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
PYTHONPATH=. python scripts/rescore_round.py \
    receipts/round_live013.json \
    --label "your-name" --chain-dir receipts \
    --out attestation-live013.json
```

Exit codes: `0` agree, `1` disagree, `2` inconclusive.

The attestation JSON records the round id, receipt hash, verdict,
every check status, L1 diffs for blue/red scores and both mechid
weight rows, claimed vs re-executed baseline work, the DuckDB
version the round recorded and the one you ran, and an
`attestation_hash` sealing the file against later edits. Publish
it where judges can attribute it to you (GitHub issue or signed
commit). The label inside is not an identity proof; the account
you publish from is.

## Compare two rescorers

```bash
PYTHONPATH=. python scripts/rescore_round.py \
    --compare attestation-a.json attestation-b.json
```

Reports whether two independent attestations for the same
receipt hash reach the same verdict, and rejects edited
attestations whose hash no longer recomputes.

## Verdicts, honestly

- **agree**: re-execution reproduced scores and both weight rows
  within tolerance (default L1 1e-9) and every other run check
  passed. Skipped checks are listed, never hidden: the sr25519
  signature check skips unless `substrateinterface` is installed
  (`requirements-chain.txt`).
- **disagree**: a check failed, or re-execution diffs under the
  same DuckDB version the round recorded.
- **inconclusive**: the receipt does not embed enough inputs, or
  re-execution diffs under a different DuckDB version than the
  round recorded. Logical work is version-dependent (demo
  baseline 26735 on DuckDB 2.0.1 vs 33001 on 1.4.1), so a diff
  across versions may be the version, not the operator. Rerun
  under the recorded version before calling it disagreement.

## Measured by the builder, 30 Dec 2026 (DuckDB 2.0.1)

- `live013`: **agree**, all four L1 diffs exactly 0, baseline
  work 1365 claimed and re-executed, prev-receipt linkage pass
  with `--chain-dir receipts`, signature skipped (no
  substrateinterface in that environment). The round recorded
  DuckDB 1.4.1; this round's numbers happen to reproduce under
  2.0.1 anyway.
- `live011`: **inconclusive** under DuckDB 2.0.1. Hash, seed and
  weights sanity pass; re-execution diffs (blue scores L1
  0.00605, baseline 2511 claimed vs 2201 re-executed) because
  the round recorded DuckDB 1.4.1. That is the version gap
  working as documented, not a pass and not hidden.

## What this does not prove

Rescoring proves the published receipt follows from its embedded
inputs under the published mechanism. It does not prove the
operator ran the round fairly in real time, that miners were
independent, or that hidden databases were unknown before commit
deadlines. Those need independent miners and validators on chain,
which remain the open gap (docs/INDEPENDENT_MINER_TRIAL.md).
