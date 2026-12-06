"""SHRINCS (draft BIP, Aug 2026) size model and reuse-shaped FXMSS trees.

Source: SHRINCS draft BIP, https://github.com/SHRINCS/shrincs-bip (SHRINCS.md,
announced on bitcoin-dev 2026-08-27). Draft and unaudited; constants below are
copied from its constants table and reproduce its stated bounds
(stateful 548-4,619 B, stateless 5,777 B, public key 48 B).

A SHRINCS key has a stateful component, an FXMSS tree of WOTS+C one-time keys,
and a stateless SLH-DSA-style fallback. The verifier accepts *any* binary tree
shape; the spec prescribes unbalanced (UXMSS) and balanced (BXMSS) shapes and
explicitly invites research on custom shapes. A leaf at depth ``l`` yields a
stateful signature of ``stateful_size(l)`` bytes, and each leaf signs once.

Reuse-shaped tree (this work)
-----------------------------
A wallet signs with its leaves in order of depth, so the q-th signature of
*every* key uses the q-th shallowest leaf. Over a population of keys, the
total stateful bytes are ``sum_q w_q * size(depth_q)`` with
``w_q = #keys signing at least q times`` (the reuse survival function). Since
size is affine in depth, minimising it over binary trees with L leaves is
exactly the Huffman problem with weights ``w_q``. The optimal tree is
therefore computable from the ledger's reuse histogram, needs no per-key
prediction (one shape for all wallets), and is valid under the unchanged
FXMSS verifier. UXMSS and BXMSS are special cases (geometric and uniform
weights respectively).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from .reuse import CostProfile, ReuseHistogram

BIP_SOURCE = "SHRINCS draft BIP (github.com/SHRINCS/shrincs-bip, 2026-08); unaudited"
PUBLIC_KEY = 48  # pk_seed + sl_root + sf_root
STATELESS_SIGNATURE = 5777  # SHRINCS_SL_SIGNATURE_SIZE
FXMSS_HEIGHT = 255  # maximum leaf depth (depth byte)
_WOTS_C = 2 + 32 * 16  # grinding counter + WOTS_C_CHAINS_SIZE


def stateful_size(depth: int) -> int:
    """Stateful SHRINCS signature bytes for a WOTS+C leaf at ``depth`` (1..255).

    depth byte + 16 B randomizer + leaf index (ceil(min(64, depth)/8) bytes) +
    FXMSS signature (WOTS+C + 16 B per authentication-path node).
    """
    if not 1 <= depth <= FXMSS_HEIGHT:
        raise ValueError(f"FXMSS leaf depth must be in 1..{FXMSS_HEIGHT}, got {depth}")
    return 1 + 16 + math.ceil(min(64, depth) / 8) + _WOTS_C + 16 * depth


@dataclass(frozen=True)
class LeafSchedule:
    """Stateful signature q (1-based) uses the q-th shallowest leaf; after all
    leaves are spent, every further signature takes the stateless path (``s_l``).

    Duck-compatible with :class:`reuse.Growth` (``total``, ``marginal``, ``q_star``,
    ``s_l``, ``t``). Stored as run-lengths, so a 2^20-leaf tree costs a few KB.
    """

    runs: tuple[tuple[int, int], ...]  # (depth, leaf count), depth ascending
    s_l: float = STATELESS_SIGNATURE
    t: float = 0.0
    _ends: list[int] = field(init=False, repr=False, compare=False)
    _bytes: list[float] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.runs or any(c <= 0 for _, c in self.runs):
            raise ValueError("schedule needs positive leaf counts")
        depths = [d for d, _ in self.runs]
        if depths != sorted(depths):
            raise ValueError("runs must be in ascending depth")
        if sum(2.0 ** -d * c for d, c in self.runs) > 1 + 1e-12:
            raise ValueError("leaf depths violate Kraft's inequality: not a binary tree")
        ends, cum, n, b = [], [], 0, 0.0
        for d, c in self.runs:
            n += c
            b += c * stateful_size(d)
            ends.append(n)
            cum.append(b)
        object.__setattr__(self, "_ends", ends)
        object.__setattr__(self, "_bytes", cum)

    @property
    def q_star(self) -> int:
        """Number of stateful signatures (= leaves)."""
        return self._ends[-1]

    @property
    def max_depth(self) -> int:
        return self.runs[-1][0]

    def marginal(self, q: int) -> float:
        """Size of the q-th signature (1-based)."""
        if q > self.q_star:
            return self.s_l + self.t
        return stateful_size(self.runs[bisect.bisect_left(self._ends, q)][0]) + self.t

    def _whole(self, n: int) -> float:
        if n <= 0:
            return 0.0
        if n >= self.q_star:
            return self._bytes[-1] + n * self.t + (n - self.q_star) * self.s_l
        i = bisect.bisect_left(self._ends, n)
        before_n, before_b = (self._ends[i - 1], self._bytes[i - 1]) if i else (0, 0.0)
        return before_b + (n - before_n) * stateful_size(self.runs[i][0]) + n * self.t

    def total(self, uses: float) -> float:
        if uses <= 0:
            return 0.0
        n = math.floor(uses)
        frac = uses - n
        return self._whole(n) + (frac * self.marginal(n + 1) if frac else 0.0)


def uxmss(depth: int = FXMSS_HEIGHT) -> LeafSchedule:
    """Left-leaning unbalanced tree: leaves at depths 1..depth, plus a second at ``depth``."""
    return LeafSchedule(tuple((d, 1) for d in range(1, depth)) + ((depth, 2),))


def bxmss(depth: int) -> LeafSchedule:
    return LeafSchedule(((depth, 2 ** depth),))


# ------------------------------------------------------------- reuse-shaped tree

def survival_weights(h: ReuseHistogram, leaves: int) -> list[float]:
    """``w[q-1]`` = keys that sign at least q times, q = 1..leaves (fractional tail
    buckets count fractionally, consistent with ``LeafSchedule.total``)."""
    pairs = sorted(zip(h.uses, h.keys))
    w = [0.0] * leaves
    for u, n in pairs:
        whole = min(leaves, math.floor(u))
        if whole:
            w[0] += n  # difference array: +n on [1, whole]
            if whole < leaves:
                w[whole] -= n
        frac = u - math.floor(u)
        if frac and math.floor(u) < leaves:
            w[math.floor(u)] += n * frac
            if math.floor(u) + 1 < leaves:
                w[math.floor(u) + 1] -= n * frac
    acc = 0.0
    for i in range(leaves):
        acc += w[i]
        w[i] = max(0.0, acc)
    return w


def huffman_lengths(weights_desc: Sequence[float]) -> list[int]:
    """Optimal binary code lengths for weights sorted in non-increasing order.

    In-place Moffat-Katajainen algorithm: O(n) time, O(1) extra memory beyond
    one float list. Returns non-decreasing lengths aligned with the input.
    """
    a = [float(x) for x in reversed(weights_desc)]  # ascending
    n = len(a)
    if n < 2:
        raise ValueError("an FXMSS tree needs at least 2 leaves")
    if any(a[i] > a[i + 1] for i in range(n - 1)):
        raise ValueError("weights must be sorted in non-increasing order")
    # phase 1: internal node weights, parent pointers
    a[0] += a[1]
    root, leaf = 0, 2
    for nxt in range(1, n - 1):
        if leaf >= n or a[root] < a[leaf]:
            a[nxt] = a[root]
            a[root] = nxt
            root += 1
        else:
            a[nxt] = a[leaf]
            leaf += 1
        if leaf >= n or (root < nxt and a[root] < a[leaf]):
            a[nxt] += a[root]
            a[root] = nxt
            root += 1
        else:
            a[nxt] += a[leaf]
            leaf += 1
    # phase 2: internal node depths
    a[n - 2] = 0
    for nxt in range(n - 3, -1, -1):
        a[nxt] = a[int(a[nxt])] + 1
    # phase 3: leaf depths
    avail, used, depth, root, nxt = 1, 0, 0, n - 2, n - 1
    while avail > 0:
        while root >= 0 and a[root] == depth:
            used += 1
            root -= 1
        while avail > used:
            a[nxt] = depth
            nxt -= 1
            avail -= 1
        avail, depth, used = 2 * used, depth + 1, 0
    return [int(x) for x in reversed(a)]


def reuse_shaped(h: ReuseHistogram, leaves: int, tail_floor: bool = True) -> LeafSchedule:
    """Signature-size-optimal FXMSS tree with ``leaves`` leaves for reuse histogram ``h``.

    Minimises sum_q w_q * 16 * depth_q (the depth-proportional part of the size;
    the 1-8 B leaf-index field is ignored in the optimisation and charged exactly
    in the evaluation).

    ``tail_floor``: a finite sampling window never observes reuse beyond its
    largest count, so those leaves get weight 0 and Huffman would bury them
    arbitrarily deep, which over-fits the window. The floor gives every leaf at
    least the smallest observed positive weight, i.e. it assumes the most-reused
    keys seen keep signing. Leaves past the observed range then form a balanced
    subtree.
    """
    w = survival_weights(h, leaves)
    if tail_floor:
        floor = min((x for x in w if x > 0), default=0.0)
        w = [max(x, floor) for x in w]
    lengths = huffman_lengths(w)
    if lengths[-1] > FXMSS_HEIGHT:
        raise ValueError(f"optimal tree is {lengths[-1]} deep; FXMSS allows {FXMSS_HEIGHT}")
    runs: list[list[int]] = []
    for d in lengths:
        if runs and runs[-1][0] == d:
            runs[-1][1] += 1
        else:
            runs.append([d, 1])
    return LeafSchedule(tuple((d, c) for d, c in runs))


# ------------------------------------------------------------------- profiles

def _profile(name: str, schedule: LeafSchedule, source: str = BIP_SOURCE) -> CostProfile:
    return CostProfile(name, source, public_key_size=PUBLIC_KEY, signature_size=schedule.marginal(1),
                       growth=schedule, fallback_signature=STATELESS_SIGNATURE,
                       status="draft BIP (Bitcoin), hash-based")


def bip_profiles() -> list[CostProfile]:
    """The two tree shapes the draft prescribes, at its recommended settings."""
    return [
        _profile("SHRINCS-UXMSS", uxmss()),       # depth 255: 256 stateful signatures
        _profile("SHRINCS-BXMSS-20", bxmss(20)),  # 2^20 constant-size signatures
    ]


def reuse_shaped_profile(h: ReuseHistogram, leaves: int, label: str | None = None) -> CostProfile:
    """Reuse-shaped SHRINCS tree trained on ``h`` (state which data in the paper)."""
    exp = math.log2(leaves)
    size = f"2^{exp:g}" if exp.is_integer() else f"{leaves}"
    return _profile(f"SHRINCS-RS-{size}" + (f" [{label}]" if label else ""), reuse_shaped(h, leaves),
                    f"{BIP_SOURCE}; custom FXMSS shape (Huffman over reuse survival) trained on {h.source}")
