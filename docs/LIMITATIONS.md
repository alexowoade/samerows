# SameRows Known Limitations

- Equivalence is adversarially tested on hidden databases plus a paid
  Red market. It is not a formal proof for general SQL.
- DuckDB logical work (operator intermediate rows plus scan input
  rows_scanned, Layer 3 metric) is a deterministic proxy for warehouse
  cost, not a Snowflake/BigQuery billing meter.
  Dialect transfer needs per-dialect validation before production use.
  requirements.txt pins duckdb==2.0.1 for CI, but that wheel dies
  with Illegal instruction on the operator PC's CPU (19 Dec 2026);
  duckdb==1.4.1 runs there as a local fallback. The worker reads
  both profile shapes (1.4 operator_cardinality /
  operator_rows_scanned under a root node, 2.0 intermediate_rows /
  rows_scanned under "operator"). The keys are equivalent, but
  optimizer plan shapes differ between versions, so absolute work
  can differ: demo original query is 33001 under 1.4.1 vs 26735
  under 2.0.1, good rewrite 16000 under both (19 Dec 2026).
  Validators must pin one DuckDB version per round; mixing
  versions in one round would break score agreement. Enforced:
  scoring refuses to run when installed DuckDB != pinned
  (default 2.0.1; operator PC sets
  SAMEROWS_PINNED_DUCKDB_VERSION=1.4.1), and every receipt carries
  duckdb_version, duckdb_pinned and a mechanism config hash that
  includes both. Benchmark numbers must be regenerated under the
  pin actually used; 2.0.1 numbers do not describe a 1.4.1 round.
- The rule-based reference miner covers eight narrow transform
  families with self-verifying search; an optional env-gated LLM
  proposer (default off) feeds candidates through the same sandbox
  plus Red self-check, but no live LLM round has been run yet.
  Red is AST-guided (literal/boundary/HAVING/diff targeting) with
  candidate cap 80 and HAVING k>100 skipped. Window dedup is
  deliberately absent: ROW_NUMBER()=1 changes tie behaviour.
- Hidden-database generator is schema-agnostic and histogram-
  weighted; cross-column/function/OR CHECKs are best effort,
  row_count capped 800/table, FK cycles best effort in DDL order.
- Postgres cost parity measured once, 30 Dec 2026, small seed:
  rho 0.822 vs buffer blocks, 0.959 vs execution time
  (docs/WAREHOUSE_PARITY.md). Production scale, real indexes and
  Snowflake/BigQuery remain unmeasured; no warehouse cost
  guarantee is claimed. Escrow compiled solc 0.8.24
  clean but undeployed, precompile ABIs to confirm. Proof explorer
  https://samerows.pages.dev shows captured chain proof plus a
  realtime judge test (dry-run weights, no chain write) backed by
  https://samerows-api.duckdns.org. Live008 (25 Dec 2026, staged
  buggy Blue, labelled staged) submitted a Red mechid 1 weight of 0.02 funded by slash
  collected from the bond ledger entry (no bonded tokens moved;
  all neurons operator-run, separate coldkeys funded by the
  operator); it is not an organic third-party break, and no
  emission or post-live008 revealed weights are captured. The 80/20
  split remains an operator step; chain split is still 50/50.
- Red bounties need challenge windows long enough for Reds to search.
  Window length is a governed parameter, tuned on testnet.
- Bounty funding (two-coldkey self-farming fix): bounty payable is
  capped at 0.8 x slash actually collected from the target Blue
  coldkey's holdback bond (half of adjusted Blue earnings withheld,
  cap 0.5); the remainder is escrowed and released only as the
  target repays slash debt. Tradeoff, stated plainly: breaking a
  fresh Blue with no bond pays Red nothing now, and if that coldkey
  is abandoned the escrowed bounty is never released. That is the
  cost of making self-farming through a second coldkey collect
  zero; established Blues fund real bounties from their bond.
  Break stake floor (live007): stake is max(provisional, 0.05), so a
  valid break of a zero-earning rewrite slashes at least 0.025 and
  nominal bounty is at least 0.02, payable only from bond collected;
  fresh bondless Blue still pays 0 now.
- Miner auth: with SAMEROWS_REQUIRE_AUTH=true, only hotkeys in
  SAMEROWS_VALIDATOR_HOTKEYS (validator permit, from metagraph
  state) may call commit/reveal; unset allowlist authorizes nobody.
  Reveal is bound to the committing hotkey and a mismatch does not
  delete the commit. Operators must set the allowlist before live
  rounds or miner calls fail closed with 403.
- Seed: live rounds refuse placeholder/predictable seeds; the seed
  derives from a real finalized block hash (agreed block number via
  --block-number with --discover). There is no block:<n> fallback.
- Standing best is per task and rerun on each round's databases;
  work numbers are never compared across databases or tasks.
  Standing-best candidates can be screened with the reference Red
  engine before ratcheting (--screen-standing-best, ~20s/round,
  opt-in); without it a wrong rewrite surviving one round can
  become the baseline until a Red breaks it.
- A candidate wall-clock timeout is retried once at 4x budget;
  still timing out on a <=50-row counterexample the original
  finished is a break (timeout evasion), while worker/infra
  failure is not. Recursive CTEs and TABLESAMPLE/USING SAMPLE
  are rejected in validation.
- NetUID 746 registered 19 Dec 2026, block 8696671, tx 8696671-0006,
  activated extrinsic 8696937-0006. Dual mechanisms live (mechid 0 Blue,
  mechid 1 Red, extrinsic 8697044-0006), commit-reveal weights on,
  identity on chain, Blue UID 1 and Red UID 2 on separate coldkeys,
  weight rows committed on both mechanisms (extrinsics 8697130-0006 and
  8697134-0006). Revealed weights captured block 8697609: mechid 0
  `{0: {1: 1.0}}`, mechid 1 `{0: {2: 1.0}}`
  (docs/NETUID_746_SNAPSHOT.json). Escrow contract compiled clean
  (solc 0.8.24) but undeployed pending `btcli evm abi` confirmation;
  continuous unattended rounds are not running yet.
- Layers 1-7 pushed through commit bc9a825 (plus audit fixes after):
  property tests, naive-vs-hardened Assay, multi-round simulation,
  gateway, GitHub PR Action, dialect checker, escrow source, GTM doc,
  active validator loop. Earlier layers:
  scan-input logical work, LIMIT/VALUES/window sandbox rules,
  canonical-hash clone collapsing, Blue self-verifying search, Red
  synthesizer with shrinker, crowded-Blue bounty scaling by
  1/max(1, S_B), disposable-coldkey burn-in ramp. The recommended
  80/20 mechanism split is a pending owner action after the
  rate-limit window clears around block 8704244, not live; chain
  split is 50/50. Validator loop is implemented (dry-run default);
  escrow deployment remains pending explicit approval.
- Assay 7/7 is on an abstract settlement model with an adapter-level
  0.25 quality gate, not the full SQL scoring path (score_round);
  without the adapter gate, noise_flood quality 0.073 went through.
- Same weights on every validator only with identical ledger,
  standing-best and clean-round state; those are validator-local.
- Burn-in: LiveChainReader does not supply age_epochs, so only
  validator-tracked clean rounds drive the ramp in live rounds.
- ValidatorLoop accepts histograms but run_live_round passes none;
  live hidden databases are not histogram-weighted today.
- Zero-PII means no table rows ingested; SQL literals and histogram
  string min/max can still contain personal data if supplied.
- config_hash covers mechanism constants and versions, not code;
  receipts/health carry git_sha only when SAMEROWS_GIT_SHA is set
  at deploy.
- Full round receipts are published for live001-live005;
  live006-live008 remain summary-only until the operator publishes
  the full receipts from the PC. No organic third-party miner,
  Postgres parity measurement, or consecutive unattended rounds yet.
- Red earns nothing when Blues are correct; no canary income yet.
  Task bank has three templates sharing one pattern family.
