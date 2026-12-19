# SameRows Testnet Runbook

Alex overrode sequencing on 19 Dec 2026: start everything now, while
PartGate still submits 20 Dec 2026. No step spends real money. Testnet only.

## Verified 19 Dec 2026 against installed bittensor 11.3.15

- `btcli --version` -> 11.3.15. Testnet reachable via SDK, block 8693830.
- `btcli subnets create-cost --network test --json` -> 1.0 test TAO at
  that moment. Cost fluctuates and creation is rate-limited network-wide.
- Wallet: `btcli wallet create -w samerows_dev -H validator`, then
  `btcli wallet new-hotkey -w samerows_dev -H miner_blue` (and miner_red).
  Mnemonics print to the terminal. They are written down offline by Alex
  and never pasted in chat or stored in this repo.
- Balance: `btcli wallet balance samerows_dev --network test`
- Create subnet: `btcli subnets create --network test -w samerows_dev -H validator`
- Activate: `btcli hparams start` (not the older start-call name).
- Register neuron: `btcli subnets register --netuid <NETUID> --network test -w <wallet> -H <hotkey>`
  Check `btcli subnets burn-cost` first. Each miner from its own coldkey
  where emission rules require it.
- Weights from validator code: `bt.set_weights(netuid, {uid: weight},
  wallet=name, hotkey=name, network="test")`. neurons/chain.py wraps
  this with dry-run default and a mainnet refusal guard.

## Dates to plan against

- Checkpoint 2 (working prototype): ends 22 Dec 2026 per secondary
  listings. Submit the local prototype honestly if mandatory. Never
  claim a NetUID we do not have.
- Final: conflicting 12 Jan and 19 Jan 2027 dates are published. Plan to
  12 Jan 2027 until organizers confirm the later date.
- Kill gate: if testnet registration is still blocked on 3 Jan 2027,
  stop and protect AjoShield (16 Jan) and CounterCall/Twilio.

## Steps in order

1. HackQuest registration and GitHub repo creation in Alex's browser.
2. Push this repo from Alex's PC (zip download, unzip, git init, push).
3. Wallet creation on Alex's PC only, one command at a time, mnemonic
   safety first. Send back only public addresses, never mnemonics.
4. Testnet TAO: faucet route is the Bittensor Discord testnet faucet
   channel. External message, exact text approved by Alex before sending.
   Need at least create-cost (1.0 test TAO when checked) plus neuron
   registration burns and fees, so request a buffer.
5. Check create-cost again immediately before creating. Create subnet,
   record NetUID, activate with hparams start, register neurons.
6. Run miner and validator services, log every round receipt so judges
   can replay scoring. Set weights dry-run first, then live on testnet.
7. Checkpoint and final submissions: repo, demo video, pitch/GTM, live
   testnet NetUID, AI-assistance and pre-existing-work disclosure. Both
   repo and demo links on the submission page. Submit a day early,
   then freeze until winners are announced.
