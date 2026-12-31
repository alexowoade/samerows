# SameRows

**Same rows. Less work. Break it if you can.**

SameRows is a Bittensor Track 1 subnet (Bittensor testnet NetUID 746) where two miner roles compete:

- **Blue Optimizers** rewrite slow analytical SQL to reduce deterministic
  logical work while returning exactly the same rows.
- **Red Falsifiers** earn bounties by submitting tiny counterexample row
  sets that break a Blue rewrite.

Only rewrites nobody can break earn. A broken Blue is slashed 0.5S and
the Red bounty is 0.4S, where stake S = max(R, 0.05) so breaking a
zero-earning incorrect rewrite still pays from its bond; payable only
from slash actually collected:
Blue earnings fund a per-coldkey holdback bond, the slash seizes that
bond first, bounty payable is capped at 0.8 x slash collected, and any
remainder is escrowed until the target coldkey repays slash debt from
later earnings; repayment funding is reserved on the escrow entry
even if the earning Red coldkey is absent that round, and
auto-releases when that coldkey owns a UID again. Attacking your own
rewrite through a second coldkey therefore collects nothing from a
fresh Blue.

## Baseline earns nothing

SameRows pays only for marginal gain over the baseline, never for
the baseline itself. The baseline is the original query, or the
standing best surviving rewrite once one exists, whichever does
less work. A Blue score is the saving fraction
`R = max(0, (B - W) / B)` against baseline work `B`, paid only at
or past a 5% floor:

- Echo the original query: saving 0, score exactly 0.
- Save under 5%: score exactly 0, however correct the rows are.
- Replay the standing best rewrite: it is the baseline now, so
  saving 0, score exactly 0. The ratchet only moves down.
- Copies and padded copies split one capped saving between them;
  the task pays its best saving once, never once per wallet.

Unearned weight is not redistributed to inflate a winner; it
burns to UID 0. That is the SunBar-style rule applied to SQL:
beat the free baseline by a real margin, or earn nothing.

## Differentiation

SameRows competes on the query text itself and adds an adversarial Red
market whose job is to falsify rewrites. No index suggestions, no DDL
from miners, ever. The realtime judge test at
https://samerows.pages.dev runs the live validator mechanism
(sandbox, Red hunt, slash/bounty) on
https://samerows-api.duckdns.org with dry-run weights and no
wallet; captured chain proof is below, and chain weight rounds
run separately from the operator PC. Verify in one command:
`python scripts/verify_live_testnet.py --offline` (receipts) or
`--require-applied` (live read-only chain check).

## Presentation pack

- Pitch and 30 second judge path: docs/PITCH.md
- Go-to-market one page: docs/GTM.md
- Two minute video script: docs/VIDEO_SCRIPT.md
- Round log: docs/ROUND_LOG.md
- Independent miner trial: docs/INDEPENDENT_MINER_TRIAL.md

## Submission checklist (Track 1, checked 27 Dec 2026)

| Required deliverable | Evidence |
|---|---|
| Project overview + track | This README; Track 1 Build a Subnet |
| Open-source repo + setup | https://github.com/alexowoade/samerows, run commands below |
| Working prototype | Realtime judge test https://samerows.pages.dev (dry-run weights, labelled) |
| Live testnet subnet + NetUID | NetUID 746, dual mechids, commit-reveal on |
| Chain weights | live011 extrinsics 8753074-0007 / 8753077-0006; live013 8753651-0006 / 8753654-0006; log in docs/ROUND_LOG.md |
| Public miners + ServeAxon | Blue 13.60.95.31:8091, Red 13.60.95.31:8092; ServeAxon 8753335-0009 / 8753339-0007 |
| One-command verification | `python scripts/verify_live_testnet.py --require-applied --require-axons` |
| Demo video | https://youtu.be/3XEG3J5kckY (Checkpoint 2; final video still to record) |
| Pitch / GTM / video | docs/PITCH.md, docs/GTM.md, docs/VIDEO_SCRIPT.md, docs/GTM_AND_MAINNET.md |
| Independent miner | Two staged reciprocal swaps proven 30 Dec 2026: Quench builder Red UID 3 (live014) and Temp3st (@0xTemp3st) Blue UID 4 (live015, weight 0.0271); protocol in docs/INDEPENDENT_MINER_TRIAL.md |

## Status and limitations (27 Dec 2026)

| Item | Status |
|---|---|
| Miners | Operator UID 1 Blue / UID 2 Red, plus independent staged-swap miners Quench builder Red UID 3 and Temp3st Blue UID 4 (30 Dec 2026) |
| Validator | Operator-run rounds from PC; continuous unattended rounds not running |
| Public endpoints | Miners + judge API on EC2 since 27 Dec 2026, validator auth on, no wallet keys on EC2 |
| Customers / billing | None / off. No revenue, no pilots claimed |
| Bond | Holdback is a ledger entry; no bonded tokens moved; escrow contract compiled, undeployed |
| Equivalence | Adversarially tested + Red-defended, not a formal proof |
| Judge test | Live mechanism, dry-run weights, no chain write per click |
| Postgres parity | Measured 30 Dec 2026, one small-seed run: rho 0.822 vs buffer blocks, 0.959 vs time (docs/WAREHOUSE_PARITY.md) |

## Independent miners (staged reciprocal swaps, 30 Dec 2026)

Both rounds below were arranged swaps with fellow hackathon
participants, labelled staged. They prove independent operators can
register, serve, and earn weight on NetUID 746. They are not
organic demand, customers, or a pilot.

- UID 3, Quench builder (fellow hackathon participant who runs
  the Quench subnet, NetUID 692), Red round live014: broke a
  planted buggy Blue from a separate server and earned mechid 1
  weight 0.00467. Extrinsics 8775995-0011 / 8775998-0007.
- UID 4, Temp3st (@0xTemp3st, fellow hackathon participant who
  runs the GlassBox subnet, NetUID 768), Blue round live015:
  correct rewrite on rotated task seed 7, mechid 0 weight
  0.0271. Extrinsic 8776914-0006. Receipt:
  receipts/round_live015.json.

## Anti-gaming, quantified (computed live, DuckDB 2.0.1)

Reproduce: `PYTHONPATH=. python scripts/anti_gaming_report.py`
(solo GOOD score 0.401534 on the demo task; numbers differ under
DuckDB 1.4.1 and the script labels its version).

| Attack | Score | Rule |
|---|---|---|
| Echo original query | 0.000000 | No saving, no pay |
| Exact clone, second hotkey | 0.000000 | Canonical-hash dedup |
| Alias-renamed clone | 0.000000 | Canonical hash ignores aliases |
| Cosmetic pair (GOOD + ELSE NULL variant) | 0.401534 combined | Sharing cap: combined == solo, farm gain 0 |
| Second hotkey, same coldkey | 0.000000 | One earner per coldkey |
| Self-attack (buggy Blue + own Red) | -0.040153 combined | Slash 0.5S > bounty 0.4S |
| Fresh Blue broken by second coldkey | 0.000000 payable now | Bounty only from slash collected; rest escrowed |

## What is proven today (updated 27 Dec 2026)

- Allowlist SQL validation: only validator-owned tables and approved
  deterministic functions. `random()`, file reads, DDL/DML and unknown
  tables are rejected before execution.
- Typed row comparison: `1`, `1.0`, `True` and `"1"` are different
  values; float cells allow 1e-9 relative tolerance (AVG rounding),
  everything else exact. Summed money columns are DECIMAL.
- Disposable worker process per query with a hard timeout, row cap,
  single-thread pinned DuckDB, external access disabled.
- Deterministic logical work: DuckDB operator intermediate rows plus
  scan input (rows_scanned), so a full scan filtering to one row is
  charged for the scan, not just its output. Five repeat runs of the
  demo evaluation returned identical work: 16000.
- Benchmark: 10 tasks, 3 schemas, all reported including 0.0% tasks.
  The 95.1% self-join and 60.3% window rewrites are handwritten,
  not miner output; four of ten tasks save under the 5% floor.
  Regenerated 25 Dec 2026 under pinned DuckDB 2.0.1: correlated
  decorrelation 26735 -> 16000 (40.2% less), redundant self-join
  410210 -> 20210 (95.1%), window RANK 101171 -> 40200 (60.3%),
  NOT IN to NOT EXISTS 1675 -> 1118 (33.3%), UNION ALL merge
  25430 -> 25220 (0.8%), HAVING and IN-to-EXISTS 0.0%. Under
  DuckDB 1.4.1 on the operator PC the same benchmark differs:
  hero 33001 -> 16000 (51.5%), IN-to-EXISTS 6979 -> 16279
  (-133.3%, worse), window 75370 -> 40200 (46.7%). Numbers are
  never mixed across versions; receipts record the pin. Full
  tables in docs/PROOF.md.
- Demo round: the buggy inner-join rewrite passes the hidden database,
  then Red breaks it with a one-row counterexample (a customer with no
  orders). Blue scores negative, Red earns a bounty, and Blue + Red
  combined net negative.
- 200 tests (198 passed + 2 skipped, DuckDB 2.0.1, clean rerun 27 Dec 2026 after Opus audit fixes), including Layers 1-7 security, economics, sandbox, miner,
  auth and validator-loop regressions. Role-aware debt settlement:
  mechid 0 weights come only from adjusted Blue scores and mechid 1
  only from adjusted Red scores, credited to the exact earning UID,
  so a dummy Red submission cannot leak a Blue score into the Red pool. Assay: all 7 scenarios HELD on an abstract settlement model
  with an adapter-level 0.25 quality gate (not the full SQL
  scoring path). 20-seed fixed-seed simulation: see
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

Live on Bittensor testnet as **NetUID 746**, registered 19 Dec 2026 at
block 8696671 (tx 8696671-0006) and activated (extrinsic 8696937-0006).
Mainnet-grade testnet configuration, all proven with extrinsics:
max_allowed_uids 128, native dual mechanisms live (mechid 0 Blue,
mechid 1 Red, equal 50/50 split, extrinsic 8697044-0006),
commit-reveal weights on, subnet identity set on chain (extrinsic
8697073-0006), UID 0 validator, UID 1 Blue miner and UID 2 Red miner
registered from separate coldkeys funded by the operator (all
neurons operator-run; not third-party miners), and validator weight rows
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
`neurons.validator:app`. Public miners are deployed on EC2 (Blue 13.60.95.31:8091, Red
13.60.95.31:8092, /health ok 27 Dec 2026) with fresh ServeAxon
announcements (Blue extrinsic 8753335-0009, Red 8753339-0007).
Still honest limits: continuous unattended validator rounds are
not running yet,
and the Subtensor EVM escrow contract is compiled clean with
solc 0.8.24 but undeployed (precompile ABIs to confirm via
`btcli evm abi`).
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
- No-row-data GitHub PR Action (`integrations/github_action/`; SQL
  literals/histogram min-max can still carry personal data if
  supplied), Gamma-ready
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


## Structural upgrades (20 Dec 2026, before Checkpoint 2 video)

- Schema-agnostic hidden databases (`samerows/generator.py`): any
  validator DDL, seeded empty/edge/Zipf-skewed tables respecting
  PK/FK/NOT NULL/CHECK best effort. Histogram weighting exists in
  the generator and GitHub PR Action; ValidatorLoop accepts
  histograms but run_live_round passes none, so live rounds are
  not histogram-weighted today.
- AST-guided Red falsifier (`samerows/red_engine.py`): literal and
  boundary mining (numeric v-1/v/v+1/v+0.01, string case/unseen,
  IN/CASE/BETWEEN), HAVING threshold group sizes k-1/k/k+1, and
  AST-diff targeting (LEFT to INNER join, dropped DISTINCT, missing
  predicate, NOT IN on nullable) before generic classes, then
  delta-debug shrink.
- Dynamic task rotation (`samerows/task_bank.py`,
  `run_live_round.py --rotate --task-seed N`): three schemas with
  per-seed randomized identifiers/constants, hidden databases
  derived post-commit in the validator loop. Optional env-gated
  LLM Blue proposer (default off, `SAMEROWS_LLM_MINER=1`): LLM
  proposes, sandbox verifies, Red self-check gates the win.
- One-command receipt replay (`scripts/verify_receipt.py`): hash
  chain, sr25519 signature, seed re-derivation, score/weight
  re-execution with L1 diff (same DuckDB version caveat stated in
  the report). Two-validator consensus test: identical weights with identical
  local state, separate mock miners and fixed databases (not a
  network test).
- Escrow compiled clean with solc 0.8.24, NOT deployed; deployment
  runbook in contracts/README.md (btcli evm abi first, chain 945).
- Postgres cost parity measured 30 Dec 2026 against real
  Postgres 16.2 (embedded, small seed, TEMP tables): Spearman
  rho 0.822 vs buffer blocks, 0.959 vs execution time, 20
  queries, rows identical in 10/10 pairs. One run, not a
  warehouse cost guarantee: docs/WAREHOUSE_PARITY.md.
- Independent rescorer (`scripts/rescore_round.py`): a second
  validator or any outsider re-executes a published receipt and
  emits a hash-sealed attestation, no wallet or keys. Builder
  check 30 Dec 2026: live013 agree (all L1 diffs 0), live011
  inconclusive across the DuckDB 1.4.1 to 2.0.1 version gap.
  docs/INDEPENDENT_RESCORER.md. Proof explorer in `site/` deployed
  at https://samerows.pages.dev (captured numbers labelled,
  realtime judge test, in-browser receipt-hash verify, 1-row
  Red break stepper).
- Live005 (20 Dec): signed receipt 56874540, real block hash,
  Blue 0.550943, mechid 0 extrinsic 8700112-0006, mechid 1
  burn-only 8700115-0006.
- Live006 (25 Dec, operator PC, DuckDB 1.4.1): clean Blue work
  3434 -> 1506, adjusted 0.028072 withheld as holdback bond,
  extrinsics 8737034-0006 / 8737037-0006. No Red submission filed.
- Live007 (25 Dec, STAGED buggy Blue): Red broke it
  (rows_differ) but bounty was 0 because the buggy rewrite earned
  0 below the saving floor. Extrinsics 8737154-0006 /
  8737157-0007. This exposed the stake-floor bug.
- Live008 (25 Dec, STAGED buggy Blue, after stake-floor fix):
  break stake 0.05, slash collected 0.025 from the funded bond,
  Red mechid 1 weight 0.02 submitted (bond is a ledger entry, no
  bonded tokens moved), mechid 1 weights {2: 0.02, 0: 0.98},
  extrinsics 8737334-0006 / 8737337-0006. Detail:
  docs/LIVE_ROUNDS_006_008.json.
- Realtime judge API live at https://samerows-api.duckdns.org
  (health checked 25 Dec 2026: ok, DuckDB 2.0.1, dry-run weights
  only, no chain transaction). Proof page:
  https://samerows.pages.dev. 80/20 split and escrow deployment
  remain operator steps on Alex's word. MIT licensed (LICENSE).


## live011-live013 + gaps 2-4 (27 Dec 2026)

- live011 clean earning round after audit fixes: Blue score
  0.057069, adjusted 0.029303, mechid 0 weights
  {1: 0.029303, 0: 0.970697} extrinsic 8753074-0007, mechid 1
  burn-only extrinsic 8753077-0006, timelocked reveal round
  35192961, receipt
  b3d818d5d5bf3da183861e5116311122340ed740d31570c58147aa9bdb1ae932.
  Summary: docs/LIVE_ROUND_011.json.
- Public persistent miners DEPLOYED on EC2 27 Dec 2026: Blue
  http://13.60.95.31:8091/health and Red
  http://13.60.95.31:8092/health both ok (systemd units in
  deploy/public-miners/, validator auth, DuckDB 2.0.1 pin, no
  wallet keys on EC2). ServeAxon published from the operator PC:
  Blue extrinsic 8753335-0009, Red extrinsic 8753339-0007.
  Revealed mechid 0 weights read back from chain: UID 1
  0.029298, UID 0 0.970702. Verify:
  scripts/verify_live_testnet.py --require-applied
  --require-axons. Detail: docs/PUBLIC_MINERS.md.
- Swap test drafts for ClearNet (776) and AXIOM (760):
  docs/SWAP_TEST.md, sent 27 Dec 2026, awaiting replies.

- live012 honest failure (27 Dec 2026): public Red returned HTTP
  500 on /red/commit because substrate-interface was missing on
  EC2 and the auth verifier could not load; weights burn-only,
  extrinsics 8753481-0006 / 8753484-0007. Fixed by installing
  substrate-interface 1.9.0 in the EC2 venv and restarting miners
  only. Detail kept in docs/PROOF.md.
- live013 (27 Dec 2026): public Red miner on EC2
  (13.60.95.31:8092) broke the staged buggy Blue, bounty payable
  0.02 mechid 1 weight to UID 2, slash collected 0.025 from the
  holdback ledger, extrinsics 8753651-0006 (mechid 0) /
  8753654-0006 (mechid 1), receipt
  a828ea96849891b95383bb63765353a6c6014bb66f0c8f27f7c4912417a7639d.
  Summary: docs/LIVE_ROUND_013.json. Verify script latest captured
  is live013 and still checks the live011 revealed proof.
