"""Reward debt ledger, keyed by coldkey when the validator knows it.

On-chain weights cannot be negative, so a broken Blue's slash is carried
as debt. Future positive scores first repay debt; only the remainder can
become weight. Debt is keyed by coldkey (``ck:<address>``) so rotating or
re-registering a hotkey under the same coldkey does not whitewash it;
callers without chain state fall back to ``uid:<uid>`` keys. The ledger
persists to a JSON file with an append-only audit log so a validator
restart does not forgive debt.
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
            {"debt": self.to_dict(), "audit": self.audit},
            indent=2, sort_keys=True))

    @classmethod
    def load(cls, path: str | Path) -> "RewardDebtLedger":
        p = Path(path)
        if not p.exists():
            return cls()
        data = json.loads(p.read_text())
        ledger = cls.from_dict(data.get("debt"))
        ledger.audit = list(data.get("audit", []))
        return ledger
