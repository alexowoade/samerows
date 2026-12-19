# SameRows Known Limitations

- Equivalence is adversarially tested on hidden databases plus a paid
  Red market. It is not a formal proof for general SQL.
- DuckDB logical work (operator intermediate rows plus scan input
  rows_scanned, Layer 3 metric) is a deterministic proxy for warehouse
  cost, not a Snowflake/BigQuery billing meter.
  Dialect transfer needs per-dialect validation before production use.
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
  8697134-0006). EVM escrow is still phase 2, not built, and continuous
  rounds are not running yet.
- Layers 1+2 pushed at commit 6b17f7d. Layers 3+4 and Layer 2 edge
  cases landed in code after that (not yet pushed at time of writing):
  scan-input logical work, LIMIT/VALUES/window sandbox rules,
  canonical-hash clone collapsing, Blue self-verifying search, Red
  synthesizer with shrinker, crowded-Blue bounty scaling by
  1/max(1, S_B), disposable-coldkey burn-in ramp. The recommended
  80/20 mechanism split is a pending owner action after the
  rate-limit window clears around block 8704244, not live; chain
  split is 50/50. Continuous validator loop and EVM escrow remain
  later layers.
