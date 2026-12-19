"""Reward debt ledger.

On-chain weights cannot be negative, so a broken Blue's slash is carried
as debt. Future positive scores first repay debt; only the remainder can
become weight. Debt never expires inside a season and is keyed by UID.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RewardDebtLedger:
    debt: dict[int, float] = field(default_factory=dict)

    def apply(self, scores: dict[int, float]) -> dict[int, float]:
        """Fold one round of scores into the ledger.

        Returns adjusted scores: positive remainders after debt repayment,
        zero for UIDs still in debt or exactly repaid.
        """
        adjusted: dict[int, float] = {}
        for uid, score in scores.items():
            if score < 0:
                self.debt[uid] = self.debt.get(uid, 0.0) + (-score)
                adjusted[uid] = 0.0
            elif score > 0:
                owed = self.debt.get(uid, 0.0)
                repaid = min(owed, score)
                if owed - repaid > 0:
                    self.debt[uid] = owed - repaid
                else:
                    self.debt.pop(uid, None)
                adjusted[uid] = score - repaid
            else:
                adjusted[uid] = 0.0
        return adjusted

    @staticmethod
    def weights_from(adjusted: dict[int, float]) -> dict[int, float]:
        positive = {uid: s for uid, s in adjusted.items() if s > 0}
        total = sum(positive.values())
        if total <= 0:
            return {}
        return {uid: s / total for uid, s in positive.items()}

    def to_dict(self) -> dict[str, float]:
        return {str(uid): amount for uid, amount in sorted(self.debt.items())}

    @classmethod
    def from_dict(cls, data: dict | None) -> "RewardDebtLedger":
        if not data:
            return cls()
        return cls(debt={int(uid): float(amount) for uid, amount in data.items()})
