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
  versions in one round would break score agreement.
- The rule-based reference miner covers eight narrow transform
  families with self-verifying search, and the Red synthesizer covers
  the classic bug classes (orphan, NULL, fan-out, boundary). Window
  dedup is deliberately absent: ROW_NUMBER()=1 changes tie behaviour.
  This proves the mechanism and basic miner viability, not
  competitiveness against LLM-driven miners.
- Red bounties need challenge windows long enough for Reds to search.
  Window length is a governed parameter, tuned on testnet.
- NetUID 746 registered 19 Dec 2026, block 8696671, tx 8696671-0006,
  activated extrinsic 8696937-0006. Dual mechanisms live (mechid 0 Blue,
  mechid 1 Red, extrinsic 8697044-0006), commit-reveal weights on,
  identity on chain, Blue UID 1 and Red UID 2 on separate coldkeys,
  weight rows committed on both mechanisms (extrinsics 8697130-0006 and
  8697134-0006). Revealed weights captured block 8697609: mechid 0
  `{0: {1: 1.0}}`, mechid 1 `{0: {2: 1.0}}`
  (docs/NETUID_746_SNAPSHOT.json). Escrow contract is written but
  undeployed/uncompiled pending `btcli evm abi` confirmation;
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
