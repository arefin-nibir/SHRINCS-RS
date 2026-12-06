"""Which scheme minimises on-chain authentication cost as key reuse varies.

Per-signature cost on a key-registry ledger is a straight line in the
new-key fraction f:

    cost(f) = sig + f * pk * (1 + state_weight)

``state_weight`` (lambda) prices a byte of state relative to a byte of history.
State is held in fast storage by every full node, so lambda > 0 is realistic.
f = 1 corresponds to UTXO/stateless ledgers (key revealed every time) and
f -> 0 to heavily reused, registered keys.

The cheapest scheme for each f is the lower envelope of these lines. Two
schemes A and B swap places at

    f* = (sig_B - sig_A) / ((pk_A - pk_B) * (1 + lambda))

so the ranking is a closed-form result, not just a simulation output.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

from .schemes import SchemeProfile


@dataclass(frozen=True)
class EnvelopeSegment:
    f_start: float
    f_end: float
    algorithm: str
    cost_at_start: float
    cost_at_end: float


def auth_cost(p: SchemeProfile, f: float, state_weight: float = 0.0) -> float:
    return p.signature_size + f * p.public_key_size * (1.0 + state_weight)


def crossover(a: SchemeProfile, b: SchemeProfile, state_weight: float = 0.0) -> float | None:
    """f at which ``a`` and ``b`` cost the same, or None if the lines are parallel."""
    dpk = (a.public_key_size - b.public_key_size) * (1.0 + state_weight)
    if dpk == 0:
        return None
    return (b.signature_size - a.signature_size) / dpk


def lower_envelope(profiles: Sequence[SchemeProfile], state_weight: float = 0.0,
                   lo: float = 0.0, hi: float = 1.0) -> list[EnvelopeSegment]:
    if not profiles:
        return []
    cuts = {lo, hi}
    for a, b in combinations(profiles, 2):
        f = crossover(a, b, state_weight)
        if f is not None and lo < f < hi:
            cuts.add(f)
    points = sorted(cuts)

    segments: list[EnvelopeSegment] = []
    for start, end in zip(points, points[1:]):
        mid = (start + end) / 2
        best = min(profiles, key=lambda p: (auth_cost(p, mid, state_weight), p.name))
        if segments and segments[-1].algorithm == best.name:
            prev = segments.pop()
            start = prev.f_start
        segments.append(EnvelopeSegment(start, end, best.name,
                                        auth_cost(best, start, state_weight),
                                        auth_cost(best, end, state_weight)))
    return segments


def sweep(profiles: Sequence[SchemeProfile], state_weight: float = 0.0, steps: int = 120,
          f_min: float = 1e-5) -> list[dict[str, object]]:
    """Cost curves sampled log-uniformly on [f_min, 1] (the regime change sits at small f)."""
    rows = []
    for i in range(steps + 1):
        f = f_min ** (1 - i / steps)
        row: dict[str, object] = {"new_key_fraction": f"{f:.6g}"}
        for p in profiles:
            row[p.name] = round(auth_cost(p, f, state_weight), 2)
        rows.append(row)
    return rows
