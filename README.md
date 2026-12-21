# SameRows

**Same rows. Less work. Break it if you can.**

SameRows is a Bittensor Track 1 subnet (Finney testnet NetUID 746) where two miner roles compete:

- **Blue Optimizers** rewrite slow analytical SQL to reduce deterministic
  logical work while returning exactly the same rows.
- **Red Falsifiers** earn bounties by submitting tiny counterexample row
  sets that break a Blue rewrite.

Only rewrites nobody can break earn. A broken Blue loses more than the Red
who broke it earns, so attacking your own rewrite loses money.

## Why this is not PlanRace

PlanRace, another entry in this hackathon, competes on structured index
plans for validator-owned SQL. SameRows competes on the query text itself
and adds an adversarial Red market whose job is to falsify rewrites. No
index suggestions, no DDL from miners, ever.

## What is proven locally today (19 Dec 2026)

- Allowlist SQL validation: only validator-owned tables and approved
  deterministic functions. `random()`, file reads, DDL/DML and unknown
  tables are rejected before execution.
- Exact typed row comparison. No float rounding: `1`, `1.0`, `True` and
  `"1"` are different values.
- Disposable worker process per query with a hard timeout, row cap,
  single-thread pinned DuckDB, external access disabled.
- Deterministic logical work: DuckDB operator intermediate rows plus
  scan input (rows_scanned), so a full scan filtering to one row is
  charged for the scan, not just its output. Five repeat runs of the
  demo evaluation returned identical work: 16000.
- Benchmark: 10 tasks, 3 schemas, all reported including 0.0% tasks.
  Highlights: correlated-subquery decorrelation 26735 -> 16000
  (40.2% less), redundant self-join 410210 -> 20210 (95.1%),
  window RANK vs correlated count 101171 -> 40200 (60.3%),
  NOT IN to NOT EXISTS 1675 -> 1118 (33.3%), UNION ALL merge
  25430 -> 25220 (0.8%), HAVING pushdown and IN to EXISTS 0.0%
  on this data. Full table in docs/PROOF.md.
- Demo round: the buggy inner-join rewrite passes the hidden database,
  then Red breaks it with a one-row counterexample (a customer with no
  orders). Blue scores negative, Red earns a bounty, and Blue + Red
  combined net negative.
- 117 tests pass (116 + 1 sr25519 test that skips without the chain
  extra), including Layers 1-7 security, economics, sandbox, miner,
  auth and validator-loop regressions. Role-aware debt settlement:
  mechid 0 weights come only from adjusted Blue scores and mechid 1
  only from adjusted Red scores, credited to the exact earning UID,
  so a dummy Red submission cannot leak a Blue score into the Red pool. Assay: all 7 scenarios HELD, wired to the real
  mechanism settlement. 20-seed preregistered simulation: see
  docs/SIMULATION_PROOF.md.
- Blue miner: self-verifying candidate search over eight transforms
  (correlated decorrelation, pre-aggregation before join, UNION ALL
  branch merge with domain filter preserved, redundant self-join
  elimination, DISTINCT removal, HAVING pushdown, OR to IN, IN/NOT IN
  to EXISTS with DDL NOT NULL proof). It solves the hero correlated
  query natively and echoes honestly (zero) when nothing survives.
  Red miner: schema-agnostic counterexample synthesizer parsing DDL
  constraints, generating orphan/NULL/fan-out/boundary micro-databases,
  verifying in the sandbox and delta-debug shrinking the break.
- Hidden databases are generated deterministically from a seed: empty
  tables, edge cases, and skewed random data. Same seed, same databases
  on every validator.
- Reward debt ledger: a broken Blue's slash carries forward, keyed by
  coldkey and persisted with an audit log, and offsets future positive
  scores before any weight is set. Weights are capped proportional to
  score with the remainder burned to UID 0, so a lone Red break cannot
  capture the whole Red emission pool.

Run it:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
PYTHONPATH=. python scripts/demo_round.py
PYTHONPATH=. python scripts/benchmark.py
PYTHONPATH=. python -m pytest -q
assay run scripts/assay_adapter.py
PYTHONPATH=. uvicorn neurons.miner:app --port 8091
PYTHONPATH=. uvicorn neurons.validator:app --port 8092
PYTHONPATH=. python scripts/smoke_test.py
PYTHONPATH=. python scripts/run_live_round.py --blue 1@http://127.0.0.1:8091 --red 2@http://127.0.0.1:8091
```

## Honest status

Live on Finney testnet as **NetUID 746**, registered 19 Dec 2026 at
block 8696671 (tx 8696671-0006) and activated (extrinsic 8696937-0006).
Mainnet-grade testnet configuration, all proven with extrinsics:
max_allowed_uids 128, native dual mechanisms live (mechid 0 Blue,
mechid 1 Red, equal 50/50 split, extrinsic 8697044-0006),
commit-reveal weights on, subnet identity set on chain (extrinsic
8697073-0006), UID 0 validator, UID 1 Blue miner and UID 2 Red miner
registered from separate non-owner coldkeys, and validator weight rows
committed on both mechanisms (mechid 0 extrinsic 8697130-0006, mechid 1
extrinsic 8697134-0006). Full log in `docs/TESTNET_RUNBOOK.md`.

Active validator loop (`neurons/validator_loop.py`) drives
commit-reveal rounds over httpx with btauth/1 sr25519-signed requests,
hidden-seed derivation from the post-commit block hash, persistent
debt ledger, dual-mechanism weight submission (dry-run by default)
and hash-chained signed round receipts; `scripts/smoke_test.py`
reads live NetUID 746 state read-only and
`scripts/run_live_round.py` runs one round (live only with --live
plus SAMEROWS_DRY_RUN=false). Miner auth is opt-in per process:
`SAMEROWS_REQUIRE_AUTH=true uvicorn neurons.miner:app --port 8091`
requires btauth/1 sr25519-signed headers on every non-health route
(401 otherwise; `/health` stays open), so the validator signer must
resolve for rounds against such a miner. Same flag guards
`neurons.validator:app`. Still honest limits: continuous
unattended rounds against public miner endpoints are not running yet,
and the Subtensor EVM escrow contract is written but undeployed
(uncompiled, precompile ABIs to confirm via `btcli evm abi`).
Revealed dual-mechanism weights captured at block 8697609:
mechid 0 `{0: {1: 1.0}}`, mechid 1 `{0: {2: 1.0}}`
(`docs/NETUID_746_SNAPSHOT.json`). Equivalence is adversarially tested plus
Red-defended, not a formal proof. See `docs/LIMITATIONS.md` and
`docs/INCENTIVE_DESIGN.md`.

## Layers 6 and 7 (19 Dec 2026)

- Property tests (`tests/test_properties.py`, Hypothesis): validator
  safety, canonical-hash invariance, ledger/weight invariants,
  single-earner settlement, self-attack negativity, no cross-mechanism
  leakage.
- Multi-round 20-seed simulation, 12 pass lines per seed including
  debt rotation, clone/Sybil caps, dummy-Red isolation, crowded-Blue
  and burn-in: docs/SIMULATION_PROOF.md. Assay naive control fails
  5 of 7 adversaries where the hardened mechanism holds 7 of 7:
  docs/ASSAY_REPORT.md.
- Zero-PII GitHub PR Action (`integrations/github_action/`), Gamma-ready
  gateway (`gateway/app.py`, in-memory jobs, no billing yet), dialect
  hazard checker (`samerows/dialects.py`), and a minimal escrow contract
  (`contracts/SameRowsEscrow.sol`) that is NOT deployed; precompile
  addresses/ABIs must be confirmed via `btcli evm abi` first.
  GTM and mainnet economics: docs/GTM_AND_MAINNET.md.

## Disclosure

Built during the 2026 Bittensor Global Hackathon with AI assistance.
Mechanism design, code and tests in this repository are new work for this
hackathon. Assay (`assay-bittensor`) is a third-party testing tool used
as a CI gate, not part of the subnet.

