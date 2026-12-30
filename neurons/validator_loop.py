"""Active validator orchestrator for SameRows NetUID 746 (Bittensor testnet).

One round, end to end:
  publish task -> Blue commits (hash only) -> hidden-database seed
  derived from the post-commit finalized block hash, so every honest
  validator generates identical hidden databases -> Blue reveals
  (hash-checked) -> Red commits against revealed targets -> Red
  reveals -> score_round with persistent coldkey debt ledger and
  standing-best ratchet -> dual-mechanism weights mechid 0 (Blue) and
  mechid 1 (Red), burn-UID {0: 1.0} on empty rounds -> hash-chained
  JSON round receipt, signed when a hotkey signer is configured.

Miner discovery and block-hash reads are injectable: production uses
LiveChainReader against Bittensor testnet; tests use fakes. Weight
submission goes through ChainAdapter and is dry-run unless the
operator explicitly disables it. Requests carry btauth/1 headers
when a signer is configured.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from neurons.auth import sign_headers
from neurons.chain import (ChainAdapter, env_config, read_block_hash,
                           read_finalized_block, read_metagraph)
from samerows.generator import generate_databases
from samerows.ledger import RewardDebtLedger
from samerows.mechanism import (BlueSubmission, RedSubmission,
                                config_hash, mechanism_config, score_round)
from samerows.red_engine import find_counterexample
from samerows.round_state import RoundStateMachine
from samerows.sandbox import (canonical_hash, duckdb_pin_error,
                              duckdb_version, pinned_duckdb_version)


@dataclass
class MinerInfo:
    uid: int
    endpoint: str
    hotkey: str = ""
    coldkey: str = ""
    age_epochs: int | None = None
    clean_rounds: int | None = None
    validator_permit: bool = False


def is_real_block_hash(value) -> bool:
    """True only for a 32-byte hex hash, never a placeholder tag."""
    if not isinstance(value, str):
        return False
    body = value[2:] if value.lower().startswith("0x") else value
    if len(body) != 64:
        return False
    try:
        int(body, 16)
    except ValueError:
        return False
    return True


def derive_seed(block_hash: str, round_id: str) -> int:
    """Hidden-DB seed from post-commit finalized block hash + round.

    The block hash does not exist when Blue commits, so miners cannot
    pre-fit the hidden databases; every validator reading the same
    finalized block derives the same seed and identical databases.
    """
    digest = hashlib.sha256(f"{block_hash}:{round_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


class LiveChainReader:
    """Read-only Bittensor testnet metagraph/block access via bittensor.

    Best-effort against the installed SDK surface; raises RuntimeError
    with the underlying cause when the chain package or network is
    unavailable, never fabricates miners or block hashes.
    """

    def __init__(self, network: str = "test", netuid: int = 746):
        self.network = network
        self.netuid = netuid
        self._subtensor = None

    def _connect(self):
        if self._subtensor is None:
            try:
                import bittensor as bt
            except ImportError as exc:
                raise RuntimeError(
                    "live chain reads need bittensor "
                    "(pip install -r requirements-chain.txt)") from exc
            subtensor_cls = getattr(bt, "Subtensor", None) \
                or getattr(bt, "subtensor")
            self._subtensor = subtensor_cls(network=self.network)
        return self._subtensor

    def current_block(self) -> tuple[int, str]:
        """(finalized block number, its real hash) for seed derivation."""
        sub = self._connect()
        block = read_finalized_block(sub)
        return block, read_block_hash(sub, block)

    def block_hash_at(self, block: int) -> tuple[int, str]:
        """Hash at an agreed finalized block number (all validators
        pass the same number, so all derive the same seed)."""
        sub = self._connect()
        return int(block), read_block_hash(sub, int(block))

    def miners(self) -> list[MinerInfo]:
        sub = self._connect()
        metagraph = read_metagraph(sub, self.netuid)
        hotkeys = list(getattr(metagraph, "hotkeys", []) or [])
        coldkeys = list(getattr(metagraph, "coldkeys", []) or [])
        axons = list(getattr(metagraph, "axons", []) or [])
        permits = list(getattr(metagraph, "validator_permit", []) or [])
        out = []
        for uid, hotkey in enumerate(hotkeys):
            endpoint = ""
            if uid < len(axons):
                axon = axons[uid]
                ip = getattr(axon, "ip", "")
                port = getattr(axon, "port", 0)
                if ip and port:
                    endpoint = f"http://{ip}:{port}"
            out.append(MinerInfo(
                uid=uid, endpoint=endpoint, hotkey=str(hotkey),
                coldkey=str(coldkeys[uid]) if uid < len(coldkeys) else "",
                validator_permit=bool(permits[uid])
                if uid < len(permits) else False))
        return out


@dataclass
class ValidatorLoop:
    chain: ChainAdapter = field(default_factory=ChainAdapter.from_env)
    dry_run: bool = True
    signer: object | None = None
    ledger_path: str | Path | None = None
    receipts_dir: str | Path | None = None
    state_path: str | Path | None = None
    http_client: httpx.Client | None = None
    timeout_s: float = 30.0
    # Screen standing-best candidates with the reference Red engine
    # before ratcheting (opt-in: a full hunt costs ~20s per round).
    screen_standing_best: bool = False
    # Seed block must be at least this many blocks after the block
    # height recorded when Blue commits closed, when both heights
    # are known. Finality lags production, so the finalized head at
    # commit close may already have been visible to miners.
    seed_block_delay: int = 2

    def __post_init__(self):
        # A signer injected on the chain adapter also signs miner
        # btauth/1 headers and the round receipt; an explicit loop
        # signer wins. Wallet resolution stays in run_live_round so
        # constructing a loop never touches key material.
        if self.signer is None:
            self.signer = getattr(self.chain, "signer", None)
        self.ledger = (RewardDebtLedger.load(self.ledger_path)
                       if self.ledger_path else RewardDebtLedger())
        # Standing best is per task {task_id: {task_id, sql, work}};
        # a legacy bare standing_best_work number is dropped, never
        # compared across databases.
        self.standing_best_by_task: dict[str, dict] = {}
        self.standing_best_work: int | None = None
        # Clean rounds per coldkey, validator-tracked for burn-in:
        # live rounds must supply this, never miner self-report.
        self.clean_rounds_by_coldkey: dict[str, int] = {}
        self._prev_receipt_hash = ""
        if self.state_path and Path(self.state_path).exists():
            state = json.loads(Path(self.state_path).read_text())
            self.standing_best_by_task = dict(
                state.get("standing_best_by_task") or {})
            self.clean_rounds_by_coldkey = {
                str(k): int(v) for k, v in
                (state.get("clean_rounds_by_coldkey") or {}).items()}
            self._prev_receipt_hash = state.get("prev_receipt_hash", "")
        self._client = self.http_client or httpx.Client(
            timeout=self.timeout_s)

    # -- transport -----------------------------------------------------
    def _post(self, miner: MinerInfo, path: str, payload: dict) -> dict:
        body = json.dumps(payload, sort_keys=True).encode()
        headers = {"content-type": "application/json"}
        if self.signer is not None:
            headers.update(sign_headers(self.signer, "POST", path, body))
        response = self._client.post(
            miner.endpoint.rstrip("/") + path, content=body,
            headers=headers)
        response.raise_for_status()
        return response.json()

    # -- one round ------------------------------------------------------
    def run_round(self, round_id: str, original_sql: str, ddl: list[str],
                  allowed_tables: set[str],
                  blue_miners: list[MinerInfo],
                  red_miners: list[MinerInfo],
                  block_hash: str | None = None,
                  hidden_databases: list[list[str]] | None = None,
                  block_hash_provider=None,
                  histograms: dict | list | None = None,
                  hidden_database_factory=None,
                  task_id: str = "",
                  uid_coldkeys: dict[int, str] | None = None,
                  ) -> dict:
        pin_error = duckdb_pin_error()
        if pin_error:
            raise RuntimeError(pin_error)
        if not task_id:
            task_id = hashlib.sha256(
                (original_sql + "\n" + "\n".join(ddl)).encode()
            ).hexdigest()[:16]
        machine = RoundStateMachine()
        errors: list[dict] = []

        # Blue commits: hash only, payload stays with the miner.
        machine.advance()  # BLUE_COMMIT
        blue_by_uid = {m.uid: m for m in blue_miners}
        for miner in blue_miners:
            try:
                resp = self._post(miner, "/blue/commit", {
                    "uid": miner.uid, "round_id": round_id,
                    "original_sql": original_sql, "ddl": ddl,
                    "allowed_tables": sorted(allowed_tables)})
                machine.commit("blue", miner.uid, resp["commit_hash"])
            except Exception as exc:
                errors.append({"role": "blue_commit", "uid": miner.uid,
                               "error": str(exc)[:300]})

        # Seed only now exists: provider invoked strictly AFTER
        # BLUE_COMMIT closes, before BLUE_REVEAL.
        block_number = None
        commit_close_block_number = None
        if block_hash_provider is not None:
            provided = block_hash_provider()
            if isinstance(provided, dict):
                block_number = provided.get("block_number")
                block_hash = provided.get("block_hash", block_hash)
                commit_close_block_number = provided.get(
                    "commit_close_block_number")
            elif isinstance(provided, tuple):
                block_number, block_hash = provided
            else:
                block_hash = provided
        if block_number is not None \
                and commit_close_block_number is not None \
                and int(block_number) < int(commit_close_block_number) \
                + self.seed_block_delay:
            msg = (f"seed block {block_number} is not at least "
                   f"{self.seed_block_delay} blocks after commit "
                   f"close block {commit_close_block_number}; its "
                   "hash may have been visible before commits closed")
            if not self.dry_run:
                raise ValueError("live round refused: " + msg)
            errors.append({"role": "seed_freshness", "error": msg})
        if not block_hash:
            raise ValueError("block_hash or block_hash_provider required")
        if not self.dry_run and not is_real_block_hash(block_hash):
            raise ValueError(
                "live round requires a real finalized block hash; "
                f"placeholder/predictable seed refused: {block_hash!r}")
        seed_source = ("finalized_block_hash"
                       if is_real_block_hash(block_hash)
                       else "placeholder_dry_run_only")
        seed = derive_seed(block_hash, round_id)
        # Canonical derivation, post-commit only: explicit databases
        # (tests) > task factory(seed) (rotated task-bank rounds) >
        # schema-agnostic generator(seed, ddl, histograms).
        if hidden_databases:
            databases = hidden_databases
        elif hidden_database_factory is not None:
            databases = hidden_database_factory(seed)
        else:
            databases = generate_databases(
                seed, count=3, ddl=ddl, histograms=histograms)

        # Blue reveals, hash-checked by the state machine.
        machine.advance()  # BLUE_REVEAL
        blues: list[BlueSubmission] = []
        for miner in blue_miners:
            if ("blue", miner.uid) not in machine.commits:
                continue
            try:
                resp = self._post(miner, "/reveal", {
                    "uid": miner.uid, "round_id": round_id, "role": "blue"})
                if not resp.get("revealed") or not machine.reveal(
                        "blue", miner.uid, resp["salt"], resp["payload"]):
                    errors.append({"role": "blue_reveal", "uid": miner.uid,
                                   "error": "reveal_hash_mismatch"})
                    continue
                payload = json.loads(resp["payload"])
                order = machine.commits[("blue", miner.uid)].order
                # Burn-in inputs are validator-supplied: tracked
                # clean rounds per coldkey (0 for a fresh coldkey, so
                # it never gets the full multiplier by omission).
                # Age stays None when the metagraph reader cannot
                # supply it; clean-round history alone drives the
                # ramp rather than pinning everyone at the floor.
                clean = miner.clean_rounds
                if clean is None and miner.coldkey:
                    clean = self.clean_rounds_by_coldkey.get(
                        miner.coldkey, 0)
                blues.append(BlueSubmission(
                    uid=miner.uid, sql=payload["rewrite_sql"],
                    commit_order=order, coldkey=miner.coldkey,
                    age_epochs=miner.age_epochs,
                    clean_rounds=clean))
            except Exception as exc:
                errors.append({"role": "blue_reveal", "uid": miner.uid,
                               "error": str(exc)[:300]})

        # Red commits against each revealed Blue target. One commit
        # per Red miner per round: every target is offered in commit
        # order and the miner only commits when it reports found=True,
        # so an honest first Blue never hides a buggy later Blue.
        machine.advance()  # RED_COMMIT
        red_by_uid = {m.uid: m for m in red_miners}
        red_target_by_uid: dict[int, str] = {}
        targets = [(canonical_hash(b.sql), b) for b in blues]
        for miner in red_miners:
            if not targets:
                break
            committed = False
            # Shuffle target order per Red (deterministic per round):
            # one commit per Red means a bondless decoy placed first
            # otherwise absorbs every Red while a later buggy Blue
            # goes unchallenged.
            ordered_targets = list(targets)
            random.Random(f"{round_id}:{miner.uid}").shuffle(
                ordered_targets)
            for target_hash, target in ordered_targets:
                try:
                    resp = self._post(miner, "/red/commit", {
                        "uid": miner.uid, "round_id": round_id,
                        "original_sql": original_sql,
                        "target_sql": target.sql, "ddl": ddl,
                        "allowed_tables": sorted(allowed_tables),
                        "target_canonical_hash": target_hash})
                    if not resp.get("found"):
                        continue
                    machine.commit("red", miner.uid, resp["commit_hash"])
                    red_target_by_uid[miner.uid] = target_hash
                    committed = True
                    break
                except Exception as exc:
                    errors.append({"role": "red_commit", "uid": miner.uid,
                                   "error": str(exc)[:300]})
                    continue
            if not committed:
                continue

        # Red reveals.
        machine.advance()  # RED_REVEAL
        reds: list[RedSubmission] = []
        for miner in red_miners:
            if ("red", miner.uid) not in machine.commits:
                continue
            try:
                resp = self._post(miner, "/reveal", {
                    "uid": miner.uid, "round_id": round_id, "role": "red",
                    "target_canonical_hash":
                        red_target_by_uid.get(miner.uid, "")})
                if not resp.get("revealed") or not machine.reveal(
                        "red", miner.uid, resp["salt"], resp["payload"]):
                    errors.append({"role": "red_reveal", "uid": miner.uid,
                                   "error": "reveal_hash_mismatch"})
                    continue
                payload = json.loads(resp["payload"])
                order = machine.commits[("red", miner.uid)].order
                reds.append(RedSubmission(
                    uid=miner.uid,
                    target_canonical_hash=payload["target_canonical_hash"],
                    rows_by_table=payload.get("rows_by_table", {}),
                    commit_order=order, coldkey=miner.coldkey))
            except Exception as exc:
                errors.append({"role": "red_reveal", "uid": miner.uid,
                               "error": str(exc)[:300]})

        # Settle.
        machine.advance()  # SETTLED
        penalties = machine.settle_penalties()
        penalty_coldkeys = {
            uid: (blue_by_uid.get(uid) or red_by_uid.get(uid)
                  or MinerInfo(uid, "")).coldkey
            for uid in penalties}
        # Snapshot inputs so the receipt can be re-executed exactly:
        # submissions (with burn-in inputs), ledger before, standing
        # best before. Revealed SQL/rows are already public to Reds.
        ledger_before = {
            "debt": self.ledger.to_dict(),
            "holdback": {str(k): v for k, v in
                         self.ledger.holdback.items()},
            "pending_bounties": copy.deepcopy(
                self.ledger.pending_bounties),
        }
        standing_best_before = copy.deepcopy(
            self.standing_best_by_task.get(task_id))
        # Current UID ownership for escrow release: caller-supplied
        # metagraph map (all UIDs) wins; otherwise every miner the
        # loop was given. An absent escrow earner not in the map
        # stays pending rather than paying a reassigned UID.
        if uid_coldkeys is None:
            uid_coldkeys = {m.uid: m.coldkey
                            for m in blue_miners + red_miners
                            if m.coldkey}
        result = score_round(
            original_sql, ddl, databases, blues, reds, allowed_tables,
            standing_best=self.standing_best_by_task.get(task_id),
            task_id=task_id, ledger=self.ledger,
            standing_screener=(find_counterexample
                               if self.screen_standing_best else None),
            non_reveal_penalties=penalties,
            non_reveal_penalty_coldkeys=penalty_coldkeys,
            uid_coldkeys=uid_coldkeys)
        if result.new_standing_best is not None:
            self.standing_best_by_task[task_id] = result.new_standing_best
            self.standing_best_work = result.new_standing_best_work
        # Clean round = valid, unbroken, earning Blue for that coldkey.
        for blue in blues:
            if not blue.coldkey:
                continue
            if result.blue_scores.get(blue.uid, 0.0) > 0:
                self.clean_rounds_by_coldkey[blue.coldkey] = (
                    self.clean_rounds_by_coldkey.get(blue.coldkey, 0) + 1)
            elif result.blue_scores.get(blue.uid, 0.0) < 0:
                self.clean_rounds_by_coldkey[blue.coldkey] = 0

        # Dual-mechanism weights, burn fallback already in the dicts.
        weight_outcomes = {}
        for mechid, weights in ((0, result.blue_weights),
                                (1, result.red_weights)):
            weight_outcomes[str(mechid)] = self.chain.set_weights(
                weights, dry_run=self.dry_run, mechid=mechid)

        receipt = {
            "round_id": round_id,
            "netuid": self.chain.netuid,
            "network": self.chain.network,
            "block_hash": block_hash,
            "block_number": block_number,
            "commit_close_block_number": commit_close_block_number,
            "seed_block_delay": self.seed_block_delay,
            "git_sha": os.environ.get("SAMEROWS_GIT_SHA", "").strip()
            or None,
            "seed_source": seed_source,
            "seed": seed,
            "task_id": task_id,
            "duckdb_version": duckdb_version(),
            "duckdb_pinned": pinned_duckdb_version(),
            "config_hash": config_hash(),
            "mechanism_config": copy.deepcopy(mechanism_config()),
            "timestamp_ns": time.time_ns(),
            "blue_uids": [b.uid for b in blues],
            "red_uids": [r.uid for r in reds],
            "original_sql": original_sql,
            "ddl": list(ddl),
            "allowed_tables": sorted(allowed_tables),
            "blue_submissions": [
                {"uid": b.uid, "sql": b.sql,
                 "commit_order": b.commit_order, "coldkey": b.coldkey,
                 "age_epochs": b.age_epochs,
                 "clean_rounds": b.clean_rounds} for b in blues],
            "red_submissions": [
                {"uid": r.uid,
                 "target_canonical_hash": r.target_canonical_hash,
                 "rows_by_table": copy.deepcopy(r.rows_by_table),
                 "commit_order": r.commit_order,
                 "coldkey": r.coldkey} for r in reds],
            "ledger_before": ledger_before,
            "standing_best_before": standing_best_before,
            "non_reveal_penalties_input": {
                str(k): v for k, v in penalties.items()},
            "non_reveal_penalty_coldkeys": {
                str(k): v for k, v in penalty_coldkeys.items()},
            "uid_coldkeys": {str(k): v for k, v in
                             sorted(uid_coldkeys.items())},
            "receipts": result.receipts,
            "blue_scores": {str(k): v for k, v in result.blue_scores.items()},
            "red_scores": {str(k): v for k, v in result.red_scores.items()},
            "adjusted_blue": {str(k): v
                              for k, v in result.adjusted_blue.items()},
            "adjusted_red": {str(k): v
                             for k, v in result.adjusted_red.items()},
            "blue_weights_mechid_0": {str(k): v
                                      for k, v in result.blue_weights.items()},
            "red_weights_mechid_1": {str(k): v
                                     for k, v in result.red_weights.items()},
            "weight_outcomes": {
                k: {kk: (vv if not isinstance(vv, dict)
                         else {str(a): b for a, b in vv.items()})
                    for kk, vv in v.items()}
                for k, v in weight_outcomes.items()},
            "non_reveal_penalties": {str(k): v
                                     for k, v in penalties.items()},
            "debt": self.ledger.to_dict(),
            # Deep copies: receipt must not mutate when later rounds
            # update loop state, or its hash stops recomputing.
            "holdback": copy.deepcopy(result.holdback),
            "pending_bounties": copy.deepcopy(result.pending_bounties),
            "bounty_payable": {str(k): v
                               for k, v in result.bounty_payable.items()},
            "bounty_escrowed": {str(k): v
                                for k, v in result.bounty_escrowed.items()},
            "slash_collected": {str(k): v
                                for k, v in result.slash_collected.items()},
            "standing_best_work": self.standing_best_work,
            "standing_best_by_task": copy.deepcopy(
                self.standing_best_by_task),
            "clean_rounds_by_coldkey": dict(
                self.clean_rounds_by_coldkey),
            "errors": errors,
            "prev_receipt_hash": self._prev_receipt_hash,
        }
        canonical = json.dumps(receipt, sort_keys=True, default=str)
        receipt["receipt_hash"] = hashlib.sha256(
            canonical.encode()).hexdigest()
        if self.signer is not None:
            receipt["signature"] = self.signer.sign(
                receipt["receipt_hash"].encode()).hex()
            receipt["signer_hotkey"] = self.signer.hotkey
        else:
            receipt["signature"] = None
            receipt["signer_hotkey"] = None
        self._prev_receipt_hash = receipt["receipt_hash"]
        self._persist(round_id, receipt)
        return receipt

    def _persist(self, round_id: str, receipt: dict) -> None:
        if self.ledger_path:
            Path(self.ledger_path).parent.mkdir(parents=True, exist_ok=True)
            self.ledger.save(self.ledger_path)
        if self.receipts_dir:
            directory = Path(self.receipts_dir)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"round_{round_id}.json").write_text(
                json.dumps(receipt, indent=2, sort_keys=True, default=str))
        if self.state_path:
            Path(self.state_path).parent.mkdir(parents=True, exist_ok=True)
            Path(self.state_path).write_text(json.dumps({
                "standing_best_by_task": self.standing_best_by_task,
                "clean_rounds_by_coldkey": self.clean_rounds_by_coldkey,
                "prev_receipt_hash": self._prev_receipt_hash,
            }, indent=2, sort_keys=True))


def loop_from_env(**kwargs) -> ValidatorLoop:
    """ValidatorLoop with env config; dry-run unless explicitly off."""
    cfg = env_config()
    kwargs.setdefault("chain", ChainAdapter.from_env())
    kwargs.setdefault("dry_run", cfg["dry_run"])
    return ValidatorLoop(**kwargs)
