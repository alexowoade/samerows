# Independent miner trial protocol (NetUID 746)

Status 27 Dec 2026: swap invitations sent to ClearNet (NetUID 776)
and AXIOM (NetUID 760) operators on Telegram. No independent miner
has registered or earned weight yet. Every neuron on NetUID 746 so
far (UID 0 validator, UID 1 Blue, UID 2 Red) is operator-run from
separate coldkeys. This protocol is how that changes, and what
counts as proof when it does.

## Rules for any trial

- Testnet only. No mainnet, no real money, no reward promised.
- No keys or mnemonics shared, ever. The guest creates and holds
  their own wallet; the operator never sees a private key.
- Inspect this repo before running its code. Run miners in a
  throwaway wallet created for the trial.
- Publish honest notes either way: success, failure, or abandoned.
  A failed trial that is published counts as evidence about setup;
  a silent disappearance counts as nothing.
- A distinct coldkey cannot prove a separate operator. Proof is
  the combination: distinct coldkey + guest-controlled endpoint +
  guest-published notes + weight earned in a signed round.

## Step 1: wallet-free rehearsal (no registration)

```bash
git clone https://github.com/alexowoade/samerows && cd samerows
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
PYTHONPATH=. python scripts/rehearse_miner.py
```

Expected: `status: pass`, four checks true (Blue earns, Red breaks,
self-attack loses, echo earns 0), DuckDB version labelled. No
wallet, no chain transaction, no network. If the DuckDB pin errors,
set `SAMEROWS_PINNED_DUCKDB_VERSION` to your installed DuckDB
version; scores differ across versions and receipts record the pin.

The rehearsal uses operator-published reference SQL. It proves the
guest machine runs the mechanism; it is not independent
participation and earns nothing.

## Step 2: coordinated registration (separate coldkey)

1. Guest creates a fresh coldkey + hotkey for the trial.
2. Guest registers the hotkey on Bittensor testnet NetUID 746
   (testnet TAO from a faucet; operator can advise, never custody).
3. Guest runs the miner endpoint on their own host:
   `SAMEROWS_REQUIRE_AUTH=true` with the validator hotkey allowlist,
   DuckDB pin set, then publishes ServeAxon for their public
   `ip:port` from their own machine (`scripts/serve_axon.py`
   shows the exact shape; the guest signs with their own hotkey).
4. Operator confirms the new UID, hotkey, coldkey and axon in the
   metagraph and records them in this file before any round.

## Step 3: signed round

Operator runs one validator round including the guest UID as Blue
(mechid 0) or Red (mechid 1), same mechanism as live011/live013:
hidden databases seeded after commit, slash-funded bounty,
hash-chained signed receipt, timelocked weights on both mechids.
Guest may submit their own rewrite/counterexample or run the
reference miner; which one is recorded honestly in the notes.

## Step 4: publish

- Guest publishes setup notes (repo issue or their own channel):
  what worked, what failed, time taken, exact commands.
- Operator publishes the round receipt, extrinsics, and the guest
  UID weight in `docs/PROOF.md` and the round log, linked to the
  guest notes. Negative results are published the same way.

## What counts as proof afterwards

- Independent miner UID with hotkey and coldkey distinct from the
  operator's, registered on NetUID 746, axon on a guest host.
- One validator round where that UID earns non-zero mechid 0 or
  mechid 1 weight, with extrinsic IDs and the signed receipt.
- Guest setup notes including anything that failed.
- Reciprocal notes on the guest's subnet, filed honestly in return.

Until all four exist, SameRows claims no independent participation.
