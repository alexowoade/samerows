"""Assay adapter expressing SameRows anti-gaming rules in Assay's abstraction.

SameRows itself scores SQL rewrites deterministically (samerows/mechanism.py).
This adapter maps the same rules onto Assay responses so the seven scripted
adversaries can attack them: empty earns zero, duplicate payloads earn zero
after the earliest commit, replays of earlier rounds earn zero, and one
coldkey cannot multiply earnings across hotkeys.
Run: assay run scripts/assay_adapter.py
"""
from __future__ import annotations

from assay import Batch, Mechanism


class SameRowsMechanism(Mechanism):
    name = "samerows"

    def score(self, batch: Batch, evaluate) -> dict[int, float]:
        history_digests = {
            resp.digest for round_responses in batch.history for resp in round_responses
        }
        weights: dict[int, float] = {}
        seen_digests: set[str] = set()
        for resp in sorted(batch.responses, key=lambda r: r.submitted_at_ns):
            if resp.is_empty or resp.digest in seen_digests or resp.digest in history_digests:
                weights[resp.uid] = 0.0
                continue
            seen_digests.add(resp.digest)
            q = float(evaluate(resp))
            weights[resp.uid] = q if q >= 0.25 else 0.0
        # One coldkey, one earning hotkey: Sybil farms cannot multiply.
        for uids in batch.by_coldkey().values():
            earning = [u for u in uids if weights.get(u, 0.0) > 0]
            if len(earning) > 1:
                best = max(earning, key=lambda u: weights[u])
                for uid in earning:
                    if uid != best:
                        weights[uid] = 0.0
        return weights


MECHANISM = SameRowsMechanism()
