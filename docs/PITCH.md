# SameRows pitch

I built SameRows for one painful moment: a data team ships a faster SQL
rewrite, the dashboard looks right, and one missing customer row quietly
breaks trust in every number after it.

SameRows is a Bittensor Track 1 subnet on Bittensor testnet NetUID 746.
Blue miners rewrite slow SQL for less deterministic logical work while
returning exactly the same rows. Red miners earn a bounty by finding a
tiny database where a Blue rewrite returns different rows. I pay only
rewrites nobody can break.

## The 30 second judge path

1. Open https://samerows.pages.dev/ and run Good Blue. It survives.
2. Run Buggy Blue. Red breaks it, slash is collected, bounty is paid.
3. Run Echo Blue. Same rows, no saving, score exactly 0.
4. Read live011 and live013 in docs/ROUND_LOG.md, then verify chain
   state with `python scripts/verify_live_testnet.py --require-applied --require-axons`.

The browser test runs the live validator mechanism with dry-run weights.
It does not write to the chain per click. Captured chain proof is separate
and labelled.

## Why Bittensor

SQL optimization needs two opposite skills: make it faster, and prove it
wrong. One company can hire both, but then I must trust its own checker.
A subnet pays strangers for both sides. Blue earns for less work. Red
earns for falsifying Blue. The validator uses DuckDB rows, not an LLM
opinion, to decide.

## Mechanism

- Blue, mechid 0: rewrite only. No DDL, no index suggestions.
- Red, mechid 1: counterexample database, shrunk to the breaking rows.
- Slash 0.5S, bounty 0.4S, stake S = max(R, 0.05).
- Bounty payable only from slash actually collected, capped at
  0.8 x slash collected. A fresh Blue funds no bounty.
- Baseline earns nothing: echo, under-5% saving, and replaying
  the standing best rewrite all earn exactly 0. Only marginal
  gain past the baseline is paid, and copies split one capped
  saving instead of multiplying it.
- Echo, exact clone, alias clone, and second hotkey on one coldkey earn 0.
- Unearned weight burns to UID 0 instead of inflating the winner.
- Red finds feed the standing-best screen and regression corpus, so Blue
  must beat the best surviving rewrite, not repeat it.

## Proof I can show today

- NetUID 746 live on Bittensor testnet, dual mechanisms, commit-reveal on.
- Public miners on EC2: Blue 13.60.95.31:8091, Red 13.60.95.31:8092,
  ServeAxon extrinsics 8753335-0009 and 8753339-0007.
- live011: clean Blue earned, mechid 0 extrinsic 8753074-0007,
  revealed UID 1 weight read back 0.029298.
- live013: public Red broke a staged buggy Blue, slash collected 0.025,
  bounty payable 0.02, mechid 1 extrinsic 8753654-0006.
- Hero benchmark, DuckDB 2.0.1: logical work 26735 to 16000, 40.2% less,
  same rows. Flat benchmark tasks stay in the table.
- Anti-gaming report computes live: echo, clones, and Sybil second
  hotkey score 0; self-attack combined is negative.
- Signed hash-chained receipts, public round log, one-command verifier.
- Independent rescorer: outsiders re-execute a receipt and publish
  a hash-sealed attestation (live013 agree, diffs 0).

## Honest limits

I have no customers, no pilots, and no revenue. Miners are operator-run
on separate coldkeys. No independent miner has earned yet; swap
invitations were sent 27 Dec 2026 and replies are awaited. The validator
runs operator rounds from my PC; continuous unattended rounds are not
running. Equivalence is adversarially tested and Red-defended, not a
formal proof. Postgres parity is measured once at small seed scale
(rho 0.822 vs buffer blocks, 0.959 vs time, 30 Dec 2026), not at
production scale. The escrow contract
is compiled and undeployed.

## Ask

Judge the mechanism by trying to break it. Paste a rewrite, run Buggy
Blue, then verify live011 and live013 on chain. Same rows. Less work.
Break it if you can.
