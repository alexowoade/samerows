# SameRows Submission Pack (draft, update video before submitting)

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
- Demo video: TO ADD
- Testnet NetUID: 746 (Finney testnet, registered 19 Dec 2026 block
  8696671, tx 8696671-0006, activated extrinsic 8696937-0006; dual
  mechanisms mechid 0 Blue / mechid 1 Red extrinsic 8697044-0006,
  commit-reveal on, identity extrinsic 8697073-0006, Blue UID 1 and
  Red UID 2 on separate coldkeys, weight rows extrinsics 8697130-0006
  and 8697134-0006)

## What is built
- Allowlist SQL sandbox: only validator-owned tables and approved
  deterministic functions, exact typed row comparison, disposable
  timeout worker, pinned DuckDB logical-work scoring.
- Blue/Red scoring with commit-reveal design, canonical AST dedup,
  one earning hotkey per coldkey, reward debt ledger.
- FastAPI miner and validator neurons, seeded hidden-database generator.
- 19 adversarial tests passing, Assay 7/7 scenarios held.
- Benchmark: 31.6%, 95.1% and 1.0% logical-work reduction across three
  structural rewrite tasks, all reported including the weak one.

## Differentiation
PlanRace competes on structured index plans for validator-owned SQL.
SameRows competes on the query text itself and adds a paid Red market
whose income comes from falsifying rewrites. No index suggestions, no
DDL from miners.

## Honest limits
Equivalence is adversarially tested on hidden databases and defended by
the Red market. It is not a formal proof for general SQL. DuckDB logical
work is a cost proxy; warehouse dialect transfer needs per-dialect
validation before production use.

## Disclosure
Built during the 2026 Bittensor Global Hackathon with AI assistance.
Assay is a third-party testing tool used as a CI gate.

## Demo video script (3 minutes, story first)
0:00 Problem: AI and ORM tools write SQL that works and quietly burns
warehouse credits. Nobody checks whether the cheaper query still returns
the same rows.
0:25 SameRows: Blue miners rewrite the query. Red miners get paid to
break the rewrite. Only rewrites nobody can break earn.
0:50 Live round: original correlated query, logical work 23402. Good
rewrite, same rows, work 16000. Echo earns zero. random() is rejected
before execution.
1:35 The break: a buggy inner-join rewrite passes the hidden database.
Red submits one customer with no orders. Rows differ. Blue is slashed,
Red earns the bounty, and Blue plus Red together lose money, so
self-attack does not pay.
2:20 Proof: 19 tests, Assay 7 of 7, determinism check identical across
five runs, benchmark numbers including the weak 1.0% task.
2:45 Close: same rows, less work, break it if you can. Repo and testnet
NetUID on screen. Try the demo round yourself from the README.

## HackQuest form fields (300 character limit each, verified 19 Dec 2026)

No Save Draft button exists. Checkpoints are separate Typeform submissions.
Checkpoint 2 Typeform: https://xsxo494365r.typeform.com/to/tUCKuQgw
ends 22 Dec 2026 16:59 WAT. Final form requires: name, project name,
Telegram (@alexowoade), email, GitHub link, track, description,
project URL, wallet address, demo video link. Testnet NetUID optional
on the form, required by Track 1 rules.

Project Description (under 300 chars):
Blue miners rewrite slow SQL for less deterministic logical work with exactly the same rows. Red miners earn bounties breaking rewrites with tiny counterexample databases. Only rewrites nobody can break earn; self-attack loses money.

Anything else (under 300 chars):
19 tests passing, Assay 7/7. Benchmark cuts 31.6%, 95.1%, 1.0%, all reported. Equivalence is adversarially tested plus Red-defended, not formal proof. Built with AI assistance. NetUID 746 live: dual mechanisms, commit-reveal, miners UID 1/2, weights set.

## Checkpoint 2 Typeform answers (filled 19 Dec 2026, not submitted)

Form: https://xsxo494365r.typeform.com/to/tUCKuQgw
Deadline: 22 Dec 2026 16:59 WAT. Video link still required.
If the browser tab closes, refill with exactly these answers:
1. Your Name: Alex Owoade
2. Project Name: SameRows
3. Telegram: @alexowoade
4. Email: alexowoade@gmail.com
5. Project Description: Blue miners rewrite slow SQL for less deterministic logical work with exactly the same rows. Red miners earn bounties breaking rewrites with tiny counterexample databases. Only rewrites nobody can break earn; self-attack loses money. Prototype status: working local prototype, 19 tests passing, Assay 7/7 held, FastAPI miner and validator neurons, benchmark logical-work cuts 31.6%, 95.1%, 1.0% across three tasks. Bittensor integration: btcli 11.3.15 verified, chain adapter wraps bt.set_weights with dry-run default. Live on Finney testnet as NetUID 746, registered 19 Dec 2026 block 8696671 (tx 8696671-0006) and activated (extrinsic 8696937-0006); max_allowed_uids 128, native dual mechanisms live (mechid 0 Blue, mechid 1 Red, equal 50/50, extrinsic 8697044-0006), commit-reveal weights on, subnet identity on chain (extrinsic 8697073-0006), UID 0 validator, Blue UID 1 and Red UID 2 registered from separate non-owner coldkeys, validator weight rows committed on both mechanisms (extrinsics 8697130-0006 and 8697134-0006). Code public on GitHub commit 1f1c12c. Not yet: continuous rounds, EVM escrow (phase 2).
6. Selected Track: Build a Subnet
7. GitHub: https://github.com/alexowoade/samerows
8. Demo/Pitch Video Link (First Draft): TO ADD after Alex approves video
