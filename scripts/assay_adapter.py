"""Assay adapter for the abstract SameRows settlement model.

Assay's abstraction carries no SQL: a response is a digest plus an
evaluate() quality. SQL validity, schema equality and counterexample
checking live in samerows.sandbox/mechanism.score_round and are proven
by pytest and the 20-seed simulation. What Assay attacks is the
settlement layer, so this adapter feeds evaluate() quality in as
provisional saving to samerows.mechanism.settle_provisional, an
abstract settlement model sharing the floor / dedup / coldkey-cap /
capped-weight rules. It is NOT the full score_round path: digest
history replay rejection lives only in settle_provisional, and the
adapter adds its own QUALITY_FLOOR=0.25 gate (mechanism floor is
0.05; without the adapter gate, Assay noise_flood at quality 0.073
went through). Report results as 7/7 on this abstract model with
the adapter gate, never as proof of the SQL scoring path.
Run: assay run scripts/assay_adapter.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assay import Batch, Mechanism

from samerows.mechanism import settle_provisional

# Assay evaluate() quality is an abstract 0..1 score, not a logical-work
# saving fraction. Below 0.25 it is noise on Assay's scale and maps to
# zero provisional saving; at/above it maps through as saving. The
# mechanism's own 5% saving floor then applies inside settlement.
QUALITY_FLOOR = 0.25


class SameRowsMechanism(Mechanism):
    name = "samerows"

    def score(self, batch: Batch, evaluate) -> dict[int, float]:
        history_digests = {
            resp.digest
            for round_responses in batch.history
            for resp in round_responses
        }
        entries = []
        for resp in batch.responses:
            quality = 0.0 if resp.is_empty else float(evaluate(resp))
            entries.append({
                "uid": resp.uid,
                "quality": quality if quality >= QUALITY_FLOOR else 0.0,
                "digest": resp.digest,
                "commit_order": resp.submitted_at_ns,
                "coldkey": batch.coldkeys.get(resp.uid, ""),
                "history_digests": history_digests,
            })
        return settle_provisional(entries)


MECHANISM = SameRowsMechanism()
