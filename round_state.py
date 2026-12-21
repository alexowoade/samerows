"""Commit-reveal round state machine.

Phases: TASK_PUBLISHED -> BLUE_COMMIT -> BLUE_REVEAL -> RED_COMMIT ->
RED_REVEAL -> SETTLED. A reveal whose payload does not hash to the
recorded commit is rejected. Committing and then not revealing earns a
small debt penalty at settlement, closing commit-griefing (commit many
hashes, reveal only the winner). Commit order is validator-recorded
sequence, never miner-claimed timestamps.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .sandbox import commit_hash

NON_REVEAL_PENALTY = 0.01


class Phase(Enum):
    TASK_PUBLISHED = "task_published"
    BLUE_COMMIT = "blue_commit"
    BLUE_REVEAL = "blue_reveal"
    RED_COMMIT = "red_commit"
    RED_REVEAL = "red_reveal"
    SETTLED = "settled"


_ORDER = list(Phase)
_COMMIT_PHASE = {"blue": Phase.BLUE_COMMIT, "red": Phase.RED_COMMIT}
_REVEAL_PHASE = {"blue": Phase.BLUE_REVEAL, "red": Phase.RED_REVEAL}


@dataclass
class _Commit:
    uid: int
    role: str
    digest: str
    order: int
    revealed: bool = False
    payload: str = ""


@dataclass
class RoundStateMachine:
    phase: Phase = Phase.TASK_PUBLISHED
    commits: dict[tuple[str, int], _Commit] = field(default_factory=dict)
    _seq: int = 0

    def advance(self) -> Phase:
        idx = _ORDER.index(self.phase)
        if idx < len(_ORDER) - 1:
            self.phase = _ORDER[idx + 1]
        return self.phase

    def commit(self, role: str, uid: int, digest: str) -> int:
        """Record a commit hash; returns validator commit order."""
        if self.phase is not _COMMIT_PHASE[role]:
            raise ValueError(f"commit_out_of_phase: {role} in {self.phase.value}")
        if (role, uid) in self.commits:
            raise ValueError("duplicate_commit")
        self._seq += 1
        self.commits[(role, uid)] = _Commit(uid, role, digest, self._seq)
        return self._seq

    def reveal(self, role: str, uid: int, salt: str, payload: str) -> bool:
        """True only if the payload hashes to the recorded commit."""
        if self.phase is not _REVEAL_PHASE[role]:
            raise ValueError(f"reveal_out_of_phase: {role} in {self.phase.value}")
        entry = self.commits.get((role, uid))
        if entry is None or entry.revealed:
            return False
        if commit_hash(uid, salt, payload) != entry.digest:
            return False
        entry.revealed = True
        entry.payload = payload
        return True

    def revealed(self, role: str) -> list[tuple[int, str, int]]:
        """(uid, payload, commit_order) for valid reveals, in commit order."""
        rows = [(c.uid, c.payload, c.order) for c in self.commits.values()
                if c.role == role and c.revealed]
        return sorted(rows, key=lambda r: r[2])

    def settle_penalties(self) -> dict[int, float]:
        """Debt penalties for commit-and-never-reveal, by uid."""
        if self.phase is not Phase.SETTLED:
            raise ValueError("penalties_before_settled")
        penalties: dict[int, float] = {}
        for c in self.commits.values():
            if not c.revealed:
                penalties[c.uid] = penalties.get(c.uid, 0.0) - NON_REVEAL_PENALTY
        return penalties
