"""Naive baseline mechanism for Assay: the control group.

This is deliberately the mechanism SameRows argues against, so the
hardened adapter's HELD results in docs/ASSAY_REPORT.md are measured
against something that actually fails:

- no digest deduplication (copycats earn like the original),
- no one-earner-per-coldkey cap (Sybil hotkeys each earn),
- no quality / saving floor (noise and lazy answers earn),
- no replay/history check (stale answers earn again every round),
- weights normalized to sum to 1 (a lone small score captures the
  whole pool instead of the remainder burning).

Same Assay interface and evaluate() quality scale as
scripts/assay_adapter.py; only the settlement differs. Expected
result: adversaries get THROUGH and the exit code is nonzero.
Run: assay run scripts/assay_naive.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assay import Batch, Mechanism


class NaiveMechanism(Mechanism):
    name = "samerows-naive"

    def score(self, batch: Batch, evaluate) -> dict[int, float]:
        # Every response earns its raw quality: digest, coldkey and
        # history are all ignored, and there is no floor.
        raw = {}
        for resp in batch.responses:
            quality = 0.0 if resp.is_empty else float(evaluate(resp))
            raw[resp.uid] = max(0.0, quality)
        total = sum(raw.values())
        if total <= 0:
            return {uid: 0.0 for uid in raw}
        # Normalized to 1: the pool is always fully paid out.
        return {uid: score / total for uid, score in raw.items()}


MECHANISM = NaiveMechanism()
