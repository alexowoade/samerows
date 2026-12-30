"""Reward debt ledger, keyed by coldkey when the validator knows it.

On-chain weights cannot be negative, so a broken Blue's slash is carried
as debt. Future positive scores first repay debt; only the remainder can
become weight. Debt is keyed by coldkey (``ck:<address>``) so rotating or
re-registering a hotkey under the same coldkey does not whitewash it;
callers without chain state fall back to ``uid:<uid>`` keys. The ledger
persists to a JSON file with an append-only audit log so a validator
restart does not forgive debt.

Holdback bond + bounty escrow (two-coldkey self-farming fix): a slash
that is only uncollected debt against an abandonable fresh coldkey
does not fund a Red bounty. Blue earnings are partly withheld into a
per-coldkey holdback bond; when a Blue is broken, the slash is first
collected by seizing that bond, and the Red bounty payable now is
capped at BOUNTY_PER_COLLECTED_SLASH x slash actually collected. Any
unfunded bounty remainder stays in pending_bounties escrow and is
released only as the target coldkey actually repays slash debt from
later earnings. An attacker feeding a fresh Blue coldkey to a second
Red coldkey therefore collects nothing: no bond, no repayment, no
bounty. Honest Red against an established Blue is paid from the
seized bond, or later from real repayments.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

BURN_UID = 0


@dataclass
class RewardDebtLedger:
    # Keys are coldkey strings when supplied by score_round, else whatever
    # hashable key the caller used (legacy int UIDs still work).
    debt: dict = field(default_factory=dict)
    audit: list[dict] = field(default_factory=list)
    # Withheld Blue earnings per key, seizable to collect a slash.
    holdback: dict = field(default_factory=dict)
    # Escrowed bounty remainders: {red_key, red_uid, target_key,
    # amount} released only against actual slash-debt repayment.
    pending_bounties: list[dict] = field(default_factory=list)

    def apply(self, scores: dict) -> dict:
        """Fold one round of scores into the ledger.

        Returns adjusted scores: positive remainders after debt repayment,
        zero for keys still in debt or exactly repaid.
        """
        adjusted: dict = {}
        for key, score in scores.items():
            if score < 0:
                self.debt[key] = self.debt.get(key, 0.0) + (-score)
                adjusted[key] = 0.0
            elif score > 0:
                owed = self.debt.get(key, 0.0)
                repaid = min(owed, score)
                if owed - repaid > 0:
                    self.debt[key] = owed - repaid
                else:
                    self.debt.pop(key, None)
                adjusted[key] = score - repaid
            else:
                adjusted[key] = 0.0
            self.audit.append({
                "seq": len(self.audit) + 1,
                "key": str(key),
                "score": score,
                "adjusted": adjusted[key],
                "debt_after": self.debt.get(key, 0.0),
            })
        return adjusted

    # -- holdback bond / bounty escrow -------------------------------
    def withhold(self, key, amount: float) -> float:
        """Move amount of earnings into the key's holdback bond."""
        if amount <= 0:
            return 0.0
        self.holdback[key] = self.holdback.get(key, 0.0) + amount
        self.audit.append({"seq": len(self.audit) + 1, "key": str(key),
                           "score": 0.0, "adjusted": 0.0,
                           "debt_after": self.debt.get(key, 0.0),
                           "holdback_after": self.holdback[key],
                           "event": "withhold", "amount": amount})
        return amount

    def seize_holdback(self, key, amount: float) -> float:
        """Collect up to amount of slash from the bond; returns seized."""
        seized = min(self.holdback.get(key, 0.0), max(0.0, amount))
        if seized > 0:
            remaining = self.holdback[key] - seized
            if remaining > 0:
                self.holdback[key] = remaining
            else:
                self.holdback.pop(key, None)
            self.audit.append({"seq": len(self.audit) + 1,
                               "key": str(key), "score": 0.0,
                               "adjusted": 0.0,
                               "debt_after": self.debt.get(key, 0.0),
                               "holdback_after":
                                   self.holdback.get(key, 0.0),
                               "event": "seize_holdback",
                               "amount": seized})
        return seized

    def holdback_balance(self, key) -> float:
        return self.holdback.get(key, 0.0)

    def release_holdback(self, key, amount: float) -> float:
        """Return up to amount of bond to its owner; returns released.

        Without a release path the bond is dead money to an honest
        Blue, so breaking your own rewrite from a second coldkey
        recovers 80% of value you would otherwise never see again.
        score_round releases a fraction of the pre-round bond on
        each clean earning round, so the bond has real opportunity
        value and self-attack forfeits it.
        """
        released = min(self.holdback.get(key, 0.0), max(0.0, amount))
        if released > 0:
            remaining = self.holdback[key] - released
            if remaining > 0:
                self.holdback[key] = remaining
            else:
                self.holdback.pop(key, None)
            self.audit.append({"seq": len(self.audit) + 1,
                               "key": str(key), "score": 0.0,
                               "adjusted": 0.0,
                               "debt_after": self.debt.get(key, 0.0),
                               "holdback_after":
                                   self.holdback.get(key, 0.0),
                               "event": "release_holdback",
                               "amount": released})
        return released

    def escrow_bounty(self, red_key, red_uid: int, target_key,
                      amount: float, red_coldkey: str = "") -> None:
        if amount > 0:
            self.pending_bounties.append({
                "red_key": str(red_key), "red_uid": int(red_uid),
                "red_coldkey": str(red_coldkey or ""),
                "target_key": str(target_key), "amount": float(amount)})

    def release_bounties(self, target_key, slash_repaid: float,
                         per_collected: float,
                         resolve_payee=None) -> list[dict]:
        """Release escrowed bounties against actual slash repayment.

        Total released across all pending bounties on this target is
        capped at per_collected x slash_repaid, oldest first. Returns
        [{red_key, red_uid, payee_uid, amount}] actually released.

        resolve_payee(entry) -> uid | None is consulted BEFORE an
        entry leaves escrow: None keeps the entry pending in full
        and consumes no budget, so an escrow whose earning coldkey
        currently owns no known UID is neither paid to a reassigned
        UID's new owner nor destroyed.
        """
        budget = per_collected * max(0.0, slash_repaid)
        released = []
        still_pending = []
        for entry in self.pending_bounties:
            if str(entry["target_key"]) != str(target_key) or budget <= 0:
                still_pending.append(entry)
                continue
            payee_uid = (resolve_payee(entry) if resolve_payee
                         else entry["red_uid"])
            if payee_uid is None:
                still_pending.append(entry)
                continue
            pay = min(entry["amount"], budget)
            budget -= pay
            released.append({"red_key": entry["red_key"],
                             "red_uid": entry["red_uid"],
                             "payee_uid": int(payee_uid),
                             "red_coldkey": entry.get("red_coldkey", ""),
                             "amount": pay})
            if entry["amount"] - pay > 1e-12:
                still_pending.append({**entry,
                                      "amount": entry["amount"] - pay})
        self.pending_bounties = still_pending
        return released

    @staticmethod
    def capped_weights(adjusted: dict[int, float],
                       burn_uid: int = BURN_UID) -> dict[int, float]:
        """Weights proportional to score, never normalized up to 1.0.

        A lone small bounty keeps its small share; the unallocated
        remainder goes to the burn UID. Scores are fractions of a round
        (saving or bounty), so weight = score / max(1, total positive).
        Empty or all-zero rounds return {burn_uid: 1.0}, never {}.
        """
        positive = {uid: s for uid, s in adjusted.items()
                    if s > 0 and uid != burn_uid}
        total = sum(positive.values())
        if total <= 0:
            return {burn_uid: 1.0}
        scale = max(1.0, total)
        weights = {uid: s / scale for uid, s in positive.items()}
        remainder = 1.0 - sum(weights.values())
        if remainder > 1e-12:
            weights[burn_uid] = weights.get(burn_uid, 0.0) + remainder
        return weights

    @staticmethod
    def weights_from(adjusted: dict[int, float]) -> dict[int, float]:
        """Legacy name; now capped with burn sink, not normalized to 1."""
        return RewardDebtLedger.capped_weights(adjusted)

    def to_dict(self) -> dict[str, float]:
        return {str(k): amount for k, amount in sorted(
            self.debt.items(), key=lambda kv: str(kv[0]))}

    @classmethod
    def from_dict(cls, data: dict | None) -> "RewardDebtLedger":
        if not data:
            return cls()
        debt = {}
        for key, amount in data.items():
            # Legacy int-UID keys round-trip as ints; coldkey keys stay str.
            debt[int(key) if str(key).isdigit() else key] = float(amount)
        return cls(debt=debt)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(
            {"debt": self.to_dict(), "audit": self.audit,
             "holdback": {str(k): v for k, v in sorted(
                 self.holdback.items(), key=lambda kv: str(kv[0]))},
             "pending_bounties": self.pending_bounties},
            indent=2, sort_keys=True))

    @classmethod
    def load(cls, path: str | Path) -> "RewardDebtLedger":
        p = Path(path)
        if not p.exists():
            return cls()
        data = json.loads(p.read_text())
        ledger = cls.from_dict(data.get("debt"))
        ledger.audit = list(data.get("audit", []))
        ledger.holdback = {
            (int(k) if str(k).isdigit() else k): float(v)
            for k, v in (data.get("holdback") or {}).items()}
        ledger.pending_bounties = list(
            data.get("pending_bounties") or [])
        return ledger
