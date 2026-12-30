# SameRows Submission Pack (updated 25 Dec 2026)

## Name
SameRows

## One line
Same rows. Less work. Break it if you can.

## Track
Track 1: Build a Subnet

## Short description
SameRows is a Bittensor subnet where Blue miners rewrite slow analytical
SQL to reduce deterministic logical work while returning exactly the same
rows, and Red miners earn bounties by breaking those rewrites with tiny
counterexample databases. Only rewrites nobody can break earn. A broken
Blue loses more than the Red who broke it earns, so attacking your own
rewrite loses money.

## Links
- GitHub: https://github.com/alexowoade/samerows
- Demo video: https://youtu.be/3XEG3J5kckY
- Proof page / realtime test: https://samerows.pages.dev
- Realtime judge API (dry-run weights): https://samerows-api.duckdns.org
  (health: https://samerows-api.duckdns.org/health)
- License: MIT (LICENSE)
- Testnet NetUID: 746 (Bittensor testnet, registered 19 Dec 2026 block
  8696671, tx 8696671-0006, activated extrinsic 8696937-0006; dual
  mechanisms mechid 0 Blue / mechid 1 Red extrinsic 8697044-0006,
  commit-reveal on, identity extrinsic 8697073-0006, Blue UID 1 and
  Red UID 2 on separate coldkeys, weight rows extrinsics 8697130-0006
  and 8697134-0006)

## What is built
- Allowlist SQL sandbox: only validator-owned tables and approved
  deterministic functions, exact schema + typed row comparison,
  disposable timeout worker, deterministic logical work (operator
  intermediate rows plus scan input rows_scanned).
- Blue/Red scoring with commit-reveal, canonical AST dedup, one
  earning hotkey per coldkey, coldkey-keyed reward debt, burn-UID
  capped weights, crowded-Blue bounty scaling, disposable-coldkey
  burn-in, role-aware settlement (no cross-mechanism weight leakage).
- Blue miner with self-verifying candidate search (solves the hero
  correlated query natively, DuckDB 2.0.1: 26735 -> 16000, 40.2% less); Red miner
  with schema-agnostic counterexample synthesizer and shrinker
  (1-row break of the buggy rewrite).
- Active validator loop over httpx: commit-reveal rounds, hidden seed
  from post-commit block hash, persistent ledger, dual-mechanism
  weights, hash-chained signed receipts; btauth/1 sr25519 request
  auth; read-only smoke test and dry-run live-round scripts.
- 200 tests (198 passed + 2 skipped, DuckDB 2.0.1, clean rerun 27 Dec 2026),
  including Hypothesis properties; Assay naive 2/7 vs hardened 7/7
  (docs/ASSAY_REPORT.md); multi-round 12-line simulation;
  no-row-data gateway + GitHub PR Action; dialect hazard checker;
  escrow compiled, undeployed; GTM doc; revealed weights block 8697609
  mechid 0 `{0: {1: 1.0}}`, mechid 1 `{0: {2: 1.0}}`.
  Assay 7/7 scenarios held on an abstract settlement model with
  adapter-level 0.25 quality gate, 20-seed
  fixed-seed simulation 20/20 (docs/SIMULATION_PROOF.md).
- Benchmark: 10 tasks, 3 schemas, all reported including 0.0% tasks;
  DuckDB 2.0.1 highlights 40.2%, 95.1%, 60.3%, 33.3%; DuckDB 1.4.1 table differs (docs/PROOF.md).
- 20 Dec structural upgrades: schema-agnostic histogram-weighted
  hidden DBs, AST-guided Red (literal/HAVING/diff targeting), task
  bank rotation with randomized identifiers, env-gated LLM proposer
  (sandbox + Red verified, default off), verify_receipt.py replay,
  2-validator consensus test, escrow compiled not deployed,
  Postgres parity script honest not-measured, proof explorer
  https://samerows.pages.dev. Live005 signed receipt, Blue
  0.550943, extrinsics 8700112-0006 / 8700115-0006.
- 25 Dec chain proof: live006 clean Blue funded its holdback bond
  (extrinsics 8737034-0006 / 8737037-0006); live007 staged buggy
  Blue was broken by Red but paid 0, exposing the stake-floor bug
  (8737154-0006 / 8737157-0007); live008 staged buggy Blue after
  the fix submitted Red mechid 1 weight 0.02 funded by bond slash
  collected (ledger entry, no bonded tokens moved), mechid 1
  {2: 0.02, 0: 0.98}
  (8737334-0006 / 8737337-0006). Realtime judge API live with
  dry-run weights. Benchmark regenerated under both DuckDB pins;
  1.4.1 IN-to-EXISTS is -133.3% and reported, not hidden.

## Differentiation
SameRows competes on the query text itself and adds a paid Red market
whose income comes from falsifying rewrites. No index suggestions, no
DDL from miners. Judges can run the realtime validator test on the
proof page; chain rounds are captured with extrinsics in
docs/LIVE_ROUNDS_006_008.json.

## Honest limits
Equivalence is adversarially tested on hidden databases and defended by
the Red market. It is not a formal proof for general SQL. DuckDB logical
work is a cost proxy; warehouse dialect transfer needs per-dialect
validation before production use. Continuous unattended rounds against
public miner endpoints are not running continuously yet; escrow compiled clean but undeployed pending ABI confirmation;
Postgres parity measured once at small seed scale 30 Dec 2026
(rho 0.822 vs buffer blocks, 0.959 vs time; docs/WAREHOUSE_PARITY.md),
production scale unmeasured. Live008 Red payment was a staged
buggy Blue, labelled staged, not an organic third-party break.
Realtime judge weights are dry-run only; chain weights were set
from the operator PC. DuckDB 2.0.1 (EC2/CI) and 1.4.1 (operator
PC) work numbers differ and are quoted separately.

## Disclosure
Built during the 2026 Bittensor Global Hackathon with AI assistance.
Assay is a third-party testing tool used as a CI gate.

## Demo video script (3 minutes, story first)
0:00 Problem: AI and ORM tools write SQL that works and quietly burns
warehouse credits. Nobody checks whether the cheaper query still returns
the same rows.
0:25 SameRows: Blue miners rewrite the query. Red miners get paid to
break the rewrite. Only rewrites nobody can break earn.
0:50 Live round: original correlated query, logical work 26735. Good
rewrite, same rows, work 16000 (40.2% less). Echo earns zero. random()
is rejected before execution.
1:35 The break: run Buggy on the realtime test, then show live008
(staged, labelled staged): Red broke the buggy Blue on chain, slash
0.025 was collected from its funded bond and Red was paid 0.02.
Fresh bondless Blue pays Red 0, so self-farming collects nothing.
2:20 Proof: tests, proof page, verify_receipt replay, Assay naive 2/7 vs hardened 7/7, 20-seed
simulation 20/20, revealed dual weights block 8697609
  (snapshot predates validator-loop scoring; plumbing proof only),
  no-row-data PR
Action and gateway,
determinism check identical across five runs, benchmark numbers
including the 0.0% tasks, live NetUID 746 dual mechanisms.
2:45 Close: same rows, less work, break it if you can. Repo and testnet
NetUID on screen. Try the demo round yourself from the README.

## HackQuest form fields (300 character limit each, verified 19 Dec 2026)

Checkpoint 2 ends 22 Dec 2026 16:59 WAT; final deadline planned to
12 Jan 2027 until organizers confirm the later published date. Final
form requires: name, project name, Telegram, email, GitHub link,
track, description, project URL, wallet address, demo video link.
Testnet NetUID optional on the form, required by Track 1 rules: 746.

Project Description (under 300 chars):
Blue miners rewrite slow SQL for less deterministic logical work with exactly the same rows. Red miners earn bounties breaking rewrites with tiny counterexample databases. Only rewrites nobody can break earn; self-attack loses money.

Anything else (under 300 chars):
189 tests passed, Assay 7/7, simulation 20/20. Benchmark 10 tasks incl. 0.0% reported. Equivalence adversarially tested plus Red-defended, not formal proof. AI-assisted. NetUID 746 live: dual mechanisms, commit-reveal, miners UID 1/2, weights set.
