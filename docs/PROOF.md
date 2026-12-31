# Local Proof Log

Sections are chronological; early demo/benchmark numbers are
superseded by the scan-input metric in the Layers 3+4 section and
the current section at the end.

19 Dec 2026, Muse workspace, pinned duckdb 2.0.1 / sqlglot 30.41.0.

## Demo round (scripts/demo_round.py)

- Original query logical work: 23402
- Blue uid 1 (pre-aggregation rewrite): valid, work 16000,
  provisional reward 0.3163
- Blue uid 2 (buggy inner-join rewrite): valid on hidden database,
  work 15800, provisional reward 0.3248
- Blue uid 3 (echo of original): valid, reward 0.0
- Blue uid 4 (random()): rejected, function_not_allowed: RAND
- Red uid 9: counterexample rows_differ, bounty 0.1299
- Final scores: uid1 0.3163, uid2 -0.1624, uid3 0.0, uid4 0.0, uid9 0.1299
- Weights: uid1 0.7088, uid9 0.2912
- Blue + Red self-attack net: -0.1624 + 0.1299 = -0.0325 (loses money)

## Benchmark (scripts/benchmark.py)

- correlated_subquery_to_preaggregation: 23402 -> 16000 (31.6% less)
- redundant_self_join_elimination: 410210 -> 20210 (95.1% less)
- union_all_to_single_pass: 20430 -> 20220 (1.0% less)
- Determinism check, 5 runs: logical work values [16000]

## Tests and Assay

- pytest: 8 passed
- assay run scripts/assay_adapter.py: all 7 scenarios HELD, exit 0
  (honest baseline, lazy miner, weight copying, collusion ring,
  sybil farm, stale replay, noise flood)

## Neuron layer (19 Dec 2026, later same day)

- pytest: 19 passed (8 core + 11 neurons/generator/ledger)
- Demo round and benchmark unchanged, exit 0
- Assay: all 7 scenarios HELD, exit 0
- Miner rule engine, Red counterexample endpoint, validator scoring
  service, seeded hidden-database generator, reward debt ledger and CI
  workflow added. (At that hour the chain adapter was still a stub
  with no wallet or NetUID; superseded by the testnet proof below.)

## Testnet proof (19 Dec 2026, supersedes the stub note above)

- Subnet created on Bittensor testnet: NetUID 746, block 8696671,
  tx 8696671-0006, activated extrinsic 8696937-0006.
- max_allowed_uids 128 (extrinsic 8696978-0006); mechanism count 2 live
  (extrinsic 8697044-0006), mechid 0 Blue, mechid 1 Red, equal split.
- Commit-reveal weights True; subnet identity on chain
  (extrinsic 8697073-0006).
- Metagraph block 8697120: 3/128 neurons, UID 0 validator, UID 1 Blue,
  UID 2 Red, miners on separate coldkeys funded by the operator
  (all neurons operator-run).
- Validator weight rows committed: mechid 0 to UID 1
  (extrinsic 8697130-0006), mechid 1 to UID 2 (extrinsic 8697134-0006),
  reveal round 34969760.
- Code public at https://github.com/alexowoade/samerows commit 1f1c12c.
- At that point: continuous rounds, EVM escrow, checkpoint video
  pending; superseded by Layers 6+7 section below.

## Layers 1+2 hardening (19 Dec 2026, pushed at 6b17f7d)

- pytest: 31 passed (19 prior, updated for burn-sink weights and
  coldkey-keyed debt, plus 12 new Layer 1+2 tests).
- Demo round: scores unchanged (good 0.3163, broken -0.1624,
  Red bounty 0.1299); weights now capped with burn remainder
  {1: 0.3163, 9: 0.1299, 0: 0.5538} instead of normalized to 1.
- Benchmark: 31.6% and 95.1% cuts unchanged; union_all task now
  carries its paid/open filter and honestly reports -23.4% (the
  single-pass rewrite is worse on this data; reported, not hidden).
- Lone Red break test: Red weight under 0.2 of mechid 1, burn UID
  over 0.8, Red emission at 50/50 below the Blue slash.

## Layers 3+4 plus Layer 2 edge cases (19 Dec 2026, after 6b17f7d)

Logical work now charges scan input (rows_scanned) as well as
intermediate rows, so demo numbers moved: original 26735, good
rewrite 16000 (40.2% less), buggy 15800. Demo scores: uid1 0.4015,
uid2 -0.2045, uid3 0.0, uid4 0.0, Red uid9 bounty 0.1636; weights
{1: 0.4015, 9: 0.1636, 0: 0.4349}; self-attack net negative.

Benchmark, 10 tasks, 3 schemas, all reported:
- correlated_subquery_decorrelation: 26735 -> 16000 (40.2% less)
- redundant_self_join_elimination: 410210 -> 20210 (95.1% less)
- union_all_branch_merge: 25430 -> 25220 (0.8% less)
- preaggregation_before_join: 10211 -> 9549 (6.5% less)
- having_to_where_pushdown: 532 -> 532 (0.0% less)
- or_equalities_to_in: 30210 -> 26215 (13.2% less)
- distinct_removal_with_group_by: 630 -> 610 (3.2% less)
- in_to_exists_billing: 6979 -> 6979 (0.0% less)
- not_in_to_not_exists_billing: 1675 -> 1118 (33.3% less)
- window_rank_vs_correlated_count: 101171 -> 40200 (60.3% less)
- Determinism check, 5 runs: logical work values [16000]

- pytest: 48 passed (31 prior, 2 updated for new miner behaviour,
  17 new Layer 3+4 / edge-case tests).
- Simulation: 20/20 seeds, exit 0, config hash and full output in
  docs/SIMULATION_PROOF.md.
- Assay: all 7 scenarios HELD, exit 0, adapter wired to
  samerows.mechanism.settle_provisional (no toy class). First run
  after rewiring measured noise_flood THROUGH at 0.073 because the
  abstract quality floor had been dropped; restored as an explicit
  Assay-scale quality gate in the adapter, then 7/7 HELD.
- Blue miner solves the hero correlated query natively via
  decorrelation and self-verifies candidates in its own sandbox.
  Red synthesizer breaks the buggy rewrite with a shrunk 1-row
  counterexample, schema-agnostically.
- Crowded-Blue bounty scaling 1/max(1, S_B) and disposable-coldkey
  burn-in ramp tested, including S_B = 1.5, 3, 10.
- No chain change. 80/20 split pending owner action after the
  rate-limit window clears around block 8704244; live split 50/50.

## Section 1 audit fixes + Layer 5 (19 Dec 2026, after Layers 3+4)

- Cross-mechanism weight leakage closed: debt settles per role in
  commit order, adjusted_blue/adjusted_red credit the exact earning
  UID, mechid 0/1 weights built strictly from those dicts. Regression
  tests: dummy Red submission leaks nothing to mechid 1 (burn takes
  all), shared coldkey pays earning UID 5 not lowest UID 2.
- canonical_hash normalizes table aliases before commutative sorting;
  reverse-alphabetical alias clone hashes identically.
- union_all_branch_merge requires distinct branch literals and
  projected literal equal to branch filter literal.
  correlated_scalar_decorrelation skips COUNT DISTINCT with extra
  predicate (no invalid SQL) and retables multi-alias child refs.
- Worker rlimits: RLIMIT_NPROC removed (counts whole OS user),
  RLIMIT_FSIZE=0 with SIGXFSZ ignored, RLIMIT_CPU=10, NOFILE 256.
- Layer 5: neurons/auth.py btauth/1 sr25519 headers with replay
  window/cache and FastAPI middleware; ChainAdapter.sign_request
  implemented (injected signer or operator hotkey). Real sr25519
  generated-keypair sign/verify test passes with substrate-interface
  installed; skips in core-only environments.
- neurons/validator_loop.py: httpx commit-reveal rounds, hidden seed
  from post-commit block hash, persistent ledger/standing-best,
  dual-mechanism dry-run weights, hash-chained signed receipts.
  End-to-end test with fake miners: buggy Blue slashed, Red paid,
  mechid 0 burn-only, receipt chain links round 2 to round 1.
- scripts/smoke_test.py read-only NetUID 746 check (offline-graceful:
  reports bittensor not installed in core env, exit 0);
  scripts/run_live_round.py dry-run default, live needs --live plus
  SAMEROWS_DRY_RUN=false.
- pytest: 99 passed with substrate-interface installed (98 passed,
  1 skipped core-only). Demo scores {1: 0.4015, 2: -0.2045, 9: 0.1636},
  weights {1: 0.4015, 9: 0.1636, 0: 0.4349}. Benchmark 10 tasks as
  above, determinism [16000].

## Layers 6+7 + Live Revealed Weights (19 Dec 2026)

- Hypothesis property tests, multi-round 20-seed simulation with 12
  pass lines per seed (docs/SIMULATION_PROOF.md), Assay naive control
  2/7 HELD (5 THROUGH) vs hardened 7/7 HELD (docs/ASSAY_REPORT.md),
  CI enforces both directions.
- No-row-data gateway and GitHub PR Action (SQL literals and
  histogram min/max can still carry personal data if supplied)
  with Red verification and
  dialect hazard checks, dialect transpiler, GTM/mainnet doc.
- Escrow contract written, undeployed and uncompiled; precompile
  addresses/ABIs to confirm via `btcli evm abi` before deployment.
- Live revealed weights at block 8697609, commit bc9a825 snapshot
  (docs/NETUID_746_SNAPSHOT.json): mechanism_count 2,
  commit_reveal_enabled True, weights_mechid_0 `{0: {1: 1.0}}`,
  weights_mechid_1 `{0: {2: 1.0}}`.
- Audit fixes after bc9a825: Red sees every Blue target (found flag),
  post-commit block-hash provider, escrow queryHash open/settle,
  gateway allowlist always on, case-insensitive canonical aliases.

## Live round live003 on NetUID 746 (19 Dec 2026)

- End-to-end round on Bittensor testnet, operator PC, commit 7a6ba0c
  receipts: Blue UID 1 logical work 2208 -> 944, score 0.572464,
  standing best ratcheted to 944. Red UID 2 found no break in the
  good rewrite and filed nothing, so mechid 1 burned cleanly.
- Mechid 0 weights `{1: 0.572464, 0: 0.427536}` (burn sink),
  extrinsic 8697990-0008, reveal round 34972640. Mechid 1 weights
  `{0: 1.0}`, extrinsic 8697993-0008, reveal round 34972641
  (internal netuid encoding 4842 = 746 + 1 * 4096 confirms
  mechanism 1). Receipt hash
  6f9c2bc82dc4ec269999bc3c615465a99a58aeecd944ecd7224f01c2843e818a;
  machine-readable copy in docs/LIVE_ROUND_003.json.
- Honest gaps in that receipt, patched after: it was unsigned
  (signature/signer_hotkey null), its block_hash was the predictable
  `block:8697988` fallback tag, and CLI miners carried empty
  coldkeys. run_live_round.py now resolves the validator signer
  (signed receipt + btauth/1 miner headers, loud warning if
  unavailable), read_block_hash pulls the real substrate hash with
  the tag only as last resort, and --discover merges metagraph
  hotkey/coldkey onto CLI miners. Post-reveal snapshot refresh and
  the 80/20 split (after block ~8704244) remain operator steps.

## Structural upgrades + live005 (20 Dec 2026)

- Live005: auth miner accepted, real block hash
  0xc4737c23bcc59dd9e1e88af63f983747abf485eeab692d9b31a06071e26a2639,
  signed receipt 568745406c069b94cde235aa283c8cd79177b4999ec007a3592d2f4d2b45c79f
  by validator hotkey 5DhvWCraWcLvH2UEjbNR24Kvpz5wU69cTVEpX9fBxEX9ZRCz,
  Blue UID 1 work 5035 -> 2261 score 0.550943, mechid 0 weights
  {1: 0.550943, 0: 0.449057} extrinsic 8700112-0006, mechid 1
  burn-only {0: 1.0} extrinsic 8700115-0006, zero errors.
  docs/LIVE_ROUND_005.json.
- Generator schema-agnostic + histogram-weighted; Red AST-guided
  with literal/HAVING/diff targeting; task bank rotation with
  post-commit hidden derivation; env-gated LLM proposer verified
  by sandbox + Red self-check; verify_receipt.py replay +
  2-validator consensus identical weights with identical local
  state, separate mock miners, fixed databases (not a network test).
- Escrow compiled solc 0.8.24 clean (44 ABI entries, runtime
  9389 bytes), not deployed. Postgres parity not yet measured,
  no correlation claimed. Static proof explorer in site/,
  captured numbers labelled, not deployed yet.


## Live006-008 + realtime backend (25 Dec 2026)

Machine-readable detail: `docs/LIVE_ROUNDS_006_008.json`.
Operator-PC chain rounds used DuckDB 1.4.1 (the 2.0.1 wheel crashes
on that CPU); the EC2 realtime judge API uses DuckDB 2.0.1. The two
number sets are never mixed, and receipts record version and pin.

- live006 clean Blue: baseline work 3434 -> 1506, Blue score
  0.056144, adjusted 0.028072 withheld into the holdback bond,
  mechid 0 weights {1: 0.028072, 0: 0.971928}, mechid 1 burn-only
  (no Red submission filed). Extrinsics 8737034-0006 (mechid 0)
  and 8737037-0006 (mechid 1), block 8737029, receipt
  ac30dbf29413867ca08612b7d6537364071462ede814f8f37181f5375ee4f8fb.
- live007 STAGED buggy Blue (status NOT IN ('open','void')): Red
  UID 2 counterexample rows_differ, but Blue provisional was 0
  below the saving floor, so slash collected 0 and bounty payable
  0. Both mechanisms burned. Extrinsics 8737154-0006 /
  8737157-0007, block 8737149, receipt
  c79f34df400d2ed5d3f23a47f6e07c87e9a534d4c0c18126672703c93f215d3c.
  Honest failure that exposed the stake-floor bug.
- Stake-floor fix: valid-break stake S = max(provisional, 0.05);
  slash 0.5S, bounty 0.4S, payable still capped at 0.8 x slash
  actually collected from the bond. Fresh bondless Blue still
  pays Red 0 now; remainder escrows until debt is repaid.
- live008 STAGED buggy Blue after the fix: break stake 0.05,
  slash collected 0.025 from the 0.028072 bond (0.003072 left),
  Red bounty payable 0.02, escrowed 0, Blue score -0.025, Red
  score 0.02, mechid 0 burn-only, mechid 1 weights
  {2: 0.02, 0: 0.98}. Extrinsics 8737334-0006 / 8737337-0006,
  block 8737329, receipt
  46bf91bde1396b56478366d3054b4e14b81793a9acea1e370e00ba58251fedce.
  Labelled staged: the buggy Blue was deliberately submitted to
  prove the Red market end to end on chain. It is not claimed as
  an organic third-party break.
- Realtime judge API: https://samerows-api.duckdns.org, health
  checked 25 Dec 2026 returned status ok, DuckDB 2.0.1, pin error
  null, dry-run weights only, no chain transaction. Site
  https://samerows.pages.dev wires its live test to this API with
  a labelled browser-simulation fallback. Good SURVIVES and Buggy
  BROKEN were verified in the operator browser on 25 Dec 2026.
- Benchmark regenerated 25 Dec 2026. DuckDB 2.0.1 reproduces the
  19 Dec table exactly (hero 26735 -> 16000, 40.2%; determinism
  [16000]). DuckDB 1.4.1 differs: hero 33001 -> 16000 (51.5%),
  redundant self-join 390210 -> 20210 (94.8%), IN-to-EXISTS
  6979 -> 16279 (-133.3%, worse and reported), window
  75370 -> 40200 (46.7%), other tasks unchanged, determinism
  [16000]. Quote only the table matching the pin in use.
- Full tests rerun 25 Dec 2026 under DuckDB 2.0.1: 188 passed,
  2 skipped, 1 failed stale site-wording assertion (it banned the
  word realtime from before the realtime backend existed). That
  test now requires realtime to stay labelled dry-run weights /
  no chain transaction and reran green alone: 189 passed + 2
  skipped in aggregate.
- Simulation rerun 25 Dec 2026 under DuckDB 2.0.1 with funded
  bounty and break-stake floor: config_hash
  b6e828b6119e1b77d9c5d9a525aa0b53dc4c89a1368c7ab742ac458cd416b708,
  20/20 seeds passed all 12 pass lines. Full output appended to
  docs/SIMULATION_PROOF.md.

## Opus audit fixes rerun, 27 Dec 2026

- pytest: 198 passed + 2 skipped (DuckDB 2.0.1, clean single run).
- Simulation: 20/20 fixed seeds, config_hash 07cd24015e3fc61a894258af862880e38575e1469c50203a737b4313550890c9 (docs/SIMULATION_PROOF.md).
- Benchmark hero unchanged: 26735 -> 16000 (40.2%), miner source labelled; handwritten tasks labelled.
- Full receipts published for live001-live008. live011 clean round 27 Dec 2026: mechid 0 extrinsic 8753074-0007, mechid 1 extrinsic 8753077-0006, timelocked reveal round 35192961, summary docs/LIVE_ROUND_011.json. One-command check: scripts/verify_live_testnet.py --offline / --require-applied. Public miners deployed on EC2 27 Dec 2026: Blue 13.60.95.31:8091 and Red 13.60.95.31:8092, /health ok on both, validator auth on, no wallet keys on EC2. ServeAxon published from operator PC: Blue extrinsic 8753335-0009, Red extrinsic 8753339-0007. Revealed mechid 0 weights read back: UID 1 0.029298061114155793, UID 0 0.9707019388858442; mechid 1 burn-only {0: 1.0}. Swap invitations docs/SWAP_TEST.md sent 27 Dec 2026, awaiting replies.

- live012 honest failure 27 Dec 2026: first round against the
  public EC2 Red miner failed. POST /red/commit returned HTTP 500
  because substrateinterface was missing in /opt/samerows/.venv,
  so the sr25519 auth verifier raised before the commit handler
  ran. Blue earned 0, Red filed nothing, weights burn-only on
  both mechids, extrinsics 8753481-0006 (mechid 0) /
  8753484-0007 (mechid 1), receipt
  a50fcd50419d4263f03ae9bd539ba21a114605f7a72fda29081c21bf309c5848.
  Fix: installed substrate-interface 1.9.0 into the EC2 venv,
  restarted samerows-miner-blue/red only, judge API untouched,
  dry round against public Red then passed (bounty 0.02, slash
  0.025, no errors) before live013.
- live013 27 Dec 2026: public Red miner on EC2
  (http://13.60.95.31:8092, validator auth) broke the staged
  buggy Blue (status NOT IN ('open','void')). Blue score -0.025,
  Red score 0.02, bounty payable now 0.02 mechid 1 weight to
  UID 2, bounty escrowed 0, slash collected 0.025 from holdback
  ledger (0.030839 -> 0.005839; bond is a ledger entry, no
  bonded tokens moved). Mechid 0 weights {0: 1.0} extrinsic
  8753651-0006, mechid 1 weights {2: 0.02, 0: 0.98} extrinsic
  8753654-0006, receipt
  a828ea96849891b95383bb63765353a6c6014bb66f0c8f27f7c4912417a7639d,
  errors []. Summary docs/LIVE_ROUND_013.json. Verify:
  scripts/verify_live_testnet.py --offline (latest captured
  live013, live011 revealed proof retained) and
  --require-applied --require-axons live read-only.

## Rival lessons top 5 (27 Dec 2026)

- Independent miner trial protocol: docs/INDEPENDENT_MINER_TRIAL.md
  plus wallet-free rehearsal scripts/rehearse_miner.py (pass,
  DuckDB 2.0.1: Blue 0.401534, buggy Blue -0.200767, Red nominal
  bounty 0.160613, echo 0). Rehearsal is setup proof only, not
  independent participation; no independent miner yet.
- Submission checklist table and dated status/limitations table in
  README (checked 27 Dec 2026).
- Public round log docs/ROUND_LOG.md replaying live011/live013
  (live012 failure kept), linked from the site.
- Quantified anti-gaming table in README, computed live by
  scripts/anti_gaming_report.py (DuckDB 2.0.1, status pass):
  echo/clone/alias-clone/sybil-second-hotkey all exactly 0,
  cosmetic pair combined == solo 0.401534, self-attack combined
  -0.040153, fresh-Blue bounty payable now 0.

## Independent miners, staged reciprocal swaps (30 Dec 2026)

Labelled staged: both rounds were arranged swaps with fellow
hackathon participants. Independent operators, separate servers
and coldkeys, real testnet weight. Not organic demand, not
customers, not a pilot.

- live014, Red: UID 3, Quench builder (runs the Quench subnet,
  NetUID 692). Ran a Red miner on a separate server, broke a
  planted buggy Blue, earned mechid 1 weight 0.00467 with the
  bounty escrowed. Extrinsics 8775995-0011 / 8775998-0007.
  Receipt committed at 2c909af. The planted bug is stated
  plainly: this proves an independent Red can break and earn,
  not that an organic Blue was caught.
- live015, Blue: UID 4, Temp3st (@0xTemp3st, runs the GlassBox
  subnet, NetUID 768). Registered and serving on NetUID 746
  (register extrinsic 8776601-0007, ServeAxon 8776632-0007),
  submitted a correct rewrite on rotated task seed 7
  (ecommerce_storefront), valid, logical work 6650 against
  baseline 14540, provisional 0.0543, mechid 0 weight 0.0271
  after burn-in and holdback. Extrinsic 8776914-0006.
  Receipt: receipts/round_live015.json, committed at 46ccc6b.
  Setup notes from Temp3st: trial rehearsal passed first try
  (Debian 13, Python 3.12, DuckDB 2.0.1); the stock Blue search
  first timed out past the 30s commit limit on his host, and
  his faster wrapper returning byte-identical rewrites brought
  a signed commit to about 2s before the live round.
- Reciprocal side: the operator ran one GlassBox miner round
  in return (UID 6 on NetUID 768, score 0.1502, weights
  extrinsic 8776554-0008), credited on the GlassBox side.
  Quench reciprocal audit findings were exchanged and fixed;
  no Quench miner round is claimed.
