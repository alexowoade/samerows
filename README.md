# SameRows

**Same rows. Less work. Break it if you can.**

SameRows is a Bittensor Track 1 subnet design where two miner roles compete:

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
- Deterministic logical work from DuckDB operator intermediate rows.
  Five repeat runs of the demo evaluation returned identical work: 16000.
- Benchmark (all tasks reported, including the weak one):
  - Correlated subquery to pre-aggregation: 23402 -> 16000 (31.6% less)
  - Redundant self-join elimination: 410210 -> 20210 (95.1% less)
  - UNION ALL to single pass: 20430 -> 20220 (1.0% less, DuckDB already
    optimizes this, which is exactly why miners must find structural wins)
- Demo round: the buggy inner-join rewrite passes the hidden database,
  then Red breaks it with a one-row counterexample (a customer with no
  orders). Blue scores negative, Red earns a bounty, and Blue + Red
  combined net negative.
- 19 tests pass. Assay: all 7 scenarios HELD.
- Miner and validator neurons run locally as FastAPI services. The Blue
  miner is a small rule engine (redundant self-join elimination, DISTINCT
  removal with GROUP BY, OR-equalities to IN) with an honest echo
  fallback that earns zero. The Red endpoint proposes counterexamples
  for the inner-join-drops-empty-side pattern and verifies them in the
  sandbox before returning. The validator scores submitted Blue/Red
  payloads and returns receipts, scores, weights and reward debt.
- Hidden databases are generated deterministically from a seed: empty
  tables, edge cases, and skewed random data. Same seed, same databases
  on every validator.
- Reward debt ledger: a broken Blue's slash carries forward and offsets
  future positive scores before any weight is set.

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
```

## Honest status

Local prototype only. Neurons run locally and make no chain calls: the
chain adapter in `neurons/chain.py` is a stub that raises
NotImplementedError until the Bittensor v11 SDK surface is verified. No
testnet NetUID yet, no wallet created, nothing registered or submitted.
Testnet deployment and the checkpoint submission are the next steps. See
`docs/TESTNET_RUNBOOK.md` and `docs/INCENTIVE_DESIGN.md`.

## Disclosure

Built during the 2026 Bittensor Global Hackathon with AI assistance.
Mechanism design, code and tests in this repository are new work for this
hackathon. Assay (`assay-bittensor`) is a third-party testing tool used
as a CI gate, not part of the subnet.
