# SameRows Known Limitations

- Equivalence is adversarially tested on hidden databases plus a paid
  Red market. It is not a formal proof for general SQL.
- DuckDB logical work (operator intermediate rows) is a deterministic
  proxy for warehouse cost, not a Snowflake/BigQuery billing meter.
  Dialect transfer needs per-dialect validation before production use.
- The rule-based reference miner covers three narrow transform families.
  It proves the mechanism, not miner competitiveness.
- Red bounties need challenge windows long enough for Reds to search.
  Window length is a governed parameter, tuned on testnet.
- NetUID 746 registered 19 Dec 2026, block 8696671, tx 8696671-0006,
  activated extrinsic 8696937-0006. Dual mechanisms live (mechid 0 Blue,
  mechid 1 Red, extrinsic 8697044-0006), commit-reveal weights on,
  identity on chain, Blue UID 1 and Red UID 2 on separate coldkeys,
  weight rows committed on both mechanisms (extrinsics 8697130-0006 and
  8697134-0006). EVM escrow is still phase 2, not built, and continuous
  rounds are not running yet.
- Layer 1+2 hardening landed in code after commit 1f1c12c (not yet
  pushed): structural parameterized counterexample loading, exact
  schema equality, capped burn-sink weights, 5% saving floor,
  standing-best ratchet, coldkey cap and coldkey-keyed persistent
  debt, commit-reveal state machine. The recommended 80/20 mechanism
  split is a pending owner action, not live; chain split is 50/50.
  Continuous validator loop, miner search and EVM escrow remain
  later layers.
