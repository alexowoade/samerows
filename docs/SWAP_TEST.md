# Swap test / audit messages (sent 27 Dec 2026)

Independent testing is not a judging requirement. It strengthens
technical execution and scalability proof: setup works outside the
operator PC and a third party can earn weight. Sent 27 Dec 2026 on Telegram to the ClearNet and AXIOM
operators; awaiting replies. Trial protocol:
docs/INDEPENDENT_MINER_TRIAL.md. Rules for any swap: testnet only, no keys or
mnemonics shared, inspect the other repo before running its code,
run miners in a throwaway wallet, publish honest notes either way.

## To ClearNet (NetUID 776)

Hi, I am building SameRows, a SQL optimization subnet on Bittensor
testnet NetUID 746: Blue miners rewrite slow SQL for less
deterministic logical work, Red miners earn bounties by breaking
rewrites with tiny counterexample databases. Realtime test:
https://samerows.pages.dev, repo:
https://github.com/alexowoade/samerows

You offered to swap: test a subnet or audit scoring code and leave
honest notes in a GitHub issue. I would value an audit of
`samerows/mechanism.py` (slash 0.5S, bounty 0.4S, payable capped
at 0.8 x slash collected) or a run as an independent Blue/Red
miner. In return I will test ClearNet as an independent miner or
audit `clearnet/engine/verifier.py` / `clearnet/scoring/mechanism.py`
and file honest notes. Testnet only, no keys shared. Interested?

## To AXIOM (NetUID 760)

Hi, I saw your message looking for an independent miner to test
AXIOM on testnet NetUID 760, no GPU required. I am building
SameRows, a SQL optimization subnet on testnet NetUID 746
(https://samerows.pages.dev, https://github.com/alexowoade/samerows).

I can test AXIOM as an independent miner if setup is CPU-only.
In return, would you test SameRows as a Blue or Red miner, or
audit the scoring mechanism? Happy to swap setup notes, proof
screenshots and honest GitHub issues. Testnet only, no keys
shared. Please send the repo and I will inspect it before running
anything.

## What counts as proof afterwards

- Independent miner UID, hotkey and coldkey distinct from the
  operator's, registered on NetUID 746.
- One validator round where that UID earns non-zero mechid 0 or
  mechid 1 weight, with extrinsic IDs and the signed receipt.
- Their setup notes / issue link, including anything that failed.
- SameRows notes on their subnet, filed honestly in return.
