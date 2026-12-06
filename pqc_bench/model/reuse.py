"""Reuse-aware cost model: which PQ signature is cheapest for a key used k times?

The aggregate model (``crossover.py``) describes reuse with one number, the
new-key fraction f. That is exact for stateless schemes, but it is wrong for
blockchain-specialised *stateful* schemes, whose cost depends on each key's
whole usage history:

* fixed stateful (XMSS / LMS, NIST SP 800-208): constant size, but at most
  ``capacity`` signatures per key. On a UTXO chain a reused address cannot
  rotate its key, so a key used more than ``capacity`` times is infeasible
  (funds would become unspendable or unsafe).
* growing stateful (SHRINCS): the q-th signature's size depends on q. Under the
  draft BIP it is the q-th leaf of the key's FXMSS tree (``shrincs.py``); the
  older Delving-2025 description is ``min(a + d*q, s_l) + t`` (``Growth``).
  After the stateful leaves run out, the built-in stateless path is used.
* stateless (ML-DSA, Falcon, SLH-DSA, MAYO, SNOVA, UOV): constant per use.

So the right input is the **per-key reuse distribution** (how many keys sign
exactly k times), not its mean. It is heavy-tailed on real chains, and it
decides the ranking.

Two public-key policies:
  reveal   - the key accompanies every signature (UTXO spends, stateless accounts)
  register - the key is written once per key generation (key registry); keys may
             be rotated, which resets a growing scheme's counter

State loss: with probability ``p_loss`` a key's signing state is lost before
use (device restore from seed). The key's signatures then use the scheme's
fallback: built in for SHRINCS, an attached stateless leaf (e.g. SLH-DSA in a
P2MR tree) for XMSS/LMS. Without a fallback, a lost state is unsafe and is
reported as infeasible.

Policies compared over the distribution (bytes per signature):
  best single  - one scheme for every key (the status quo of all prior work)
  two-class    - scheme A for keys used <= T times, B otherwise (wallets can
                 approximate this: single-use change/HD addresses vs. published
                 reusable addresses)
  oracle       - the best scheme per reuse count. An upper bound on what
                 reuse-awareness can save.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..storage import iter_rows
from .schemes import SchemeProfile

REVEAL, REGISTER = "reveal", "register"
INFEASIBLE = math.inf


@dataclass(frozen=True)
class Growth:
    """Signature q (1-based) costs ``min(a + d*q, s_l) + t`` bytes."""

    a: float
    d: float
    s_l: float
    t: float

    @property
    def q_star(self) -> int:
        """Last q for which the stateful path is not larger than the fallback."""
        return max(0, math.floor((self.s_l - self.a) / self.d))

    def marginal(self, q: int) -> float:
        """Size of the q-th signature."""
        return min(self.a + self.d * q, self.s_l) + self.t

    def total(self, uses: float) -> float:
        """Sum of the first ``uses`` signature sizes (``uses`` may be fractional for tail buckets)."""
        if uses <= 0:
            return 0.0
        q = min(uses, self.q_star)
        stateful = q * (self.a + self.t) + self.d * q * (q + 1) / 2
        return stateful + max(0.0, uses - self.q_star) * (self.s_l + self.t)


@dataclass(frozen=True)
class CostProfile:
    name: str
    source: str
    public_key_size: float
    signature_size: float  # fixed per-signature size (ignored when ``growth`` is set)
    capacity: int | None = None  # signatures per key; None = unlimited
    growth: Growth | None = None
    fallback_signature: float | None = None  # per signature after state loss
    fallback_public_key: float = 0.0  # extra key revealed when falling back
    status: str = ""  # standardisation status (used by the conservative portfolio)

    @property
    def onramp_candidate(self) -> bool:
        """Not yet standardised by NIST (additional-signature on-ramp)."""
        return "additional signatures" in self.status

    @property
    def kind(self) -> str:
        if self.growth:
            return "stateful-growing"
        return "stateful-fixed" if self.capacity else "stateless"

    def signature_bytes(self, uses: float) -> float:
        return self.growth.total(uses) if self.growth else uses * self.signature_size


def from_scheme(p: SchemeProfile) -> CostProfile:
    return CostProfile(p.name, "measured", p.public_key_size, p.signature_size, p.signatures_per_key,
                       status=p.status)


def spec_profiles() -> list[CostProfile]:
    """Schemes that cannot be timed here; their sizes come from specifications.

    Both enter the model with their origin recorded in every output row.
    """
    return [
        # liboqs 0.14 implements LMS verify-only; sizes = RFC 8554 / SP 800-208
        # parameter set LMS_SHA256_M32_H5 + LMOTS_SHA256_N32_W8 (as reported by liboqs).
        CostProfile("LMS_SHA256_H5_W8", "spec (RFC 8554, SP 800-208); untimed: liboqs LMS is verify-only",
                    public_key_size=60, signature_size=1296, capacity=32),
        # SHRINCS draft BIP (Aug 2026): UXMSS and BXMSS-20 shapes, see shrincs.py
        *_bip_profiles(),
    ]


def _bip_profiles() -> list[CostProfile]:
    from .shrincs import bip_profiles  # shrincs builds on this module

    return bip_profiles()


def legacy_shrincs_profile() -> CostProfile:
    """SHRINCS as first described (Delving Bitcoin #2158, 2025-12-11): size(q) =
    min(292 + 16q, s_l) + 16, pk 16 B; s_l = 5,776 B (Blockstream parameter search,
    2026-08-06). Superseded by the draft BIP; kept for sensitivity analysis only."""
    return CostProfile("SHRINCS-Delving-2025", "Delving Bitcoin #2158 (2025-12); superseded by the draft BIP",
                       public_key_size=16, signature_size=324,
                       growth=Growth(a=292, d=16, s_l=5776, t=16), fallback_signature=5776 + 16)


def attach_fallback(profiles: Sequence[CostProfile], fallback: CostProfile | None) -> list[CostProfile]:
    """Give fixed-stateful schemes a stateless fallback leaf (P2MR-style), if one is available."""
    if fallback is None:
        return list(profiles)
    return [replace(p, fallback_signature=fallback.signature_size, fallback_public_key=fallback.public_key_size)
            if p.kind == "stateful-fixed" and p.fallback_signature is None else p
            for p in profiles]


# ----------------------------------------------------------------- key costs

def _normal_cost(p: CostProfile, k: float, policy: str, rotate_every: int | None) -> float:
    if policy == REVEAL:
        if p.capacity is not None and k > p.capacity:
            return INFEASIBLE  # a reused address cannot rotate its key
        return p.signature_bytes(k) + k * p.public_key_size
    # register: one key registration per key generation
    if p.capacity is not None:
        return math.ceil(k / p.capacity) * p.public_key_size + p.signature_bytes(k)
    if p.growth and rotate_every:
        full, rest = divmod(k, rotate_every)
        keys = full + (1 if rest > 0 else 0)
        return keys * p.public_key_size + full * p.growth.total(rotate_every) + p.growth.total(rest)
    return p.public_key_size + p.signature_bytes(k)


def _fallback_cost(p: CostProfile, k: float, policy: str) -> float:
    if p.kind == "stateless":
        return _normal_cost(p, k, policy, None)
    if p.fallback_signature is None:
        return INFEASIBLE  # lost state and no fallback: cannot sign safely
    if policy == REVEAL:
        return k * (p.fallback_signature + p.public_key_size + p.fallback_public_key)
    return p.public_key_size + p.fallback_public_key + k * p.fallback_signature


@dataclass(frozen=True)
class DualLeaf:
    """An address committing to a stateful leaf AND a stateless leaf (P2MR-style tree).

    Each spend uses the cheaper leaf for the key's *current* use count. The
    stateful leaf's marginal cost never decreases with use (growing, or flat
    until capacity), so the per-use optimum is "stateful for the first q_s
    uses, stateless after". This needs **no prediction of future reuse**.
    A lost signing state just means the stateless leaf is used from then on.

    Cost: one extra Merkle-path hash (``path_bytes``) per spend on revealing
    ledgers. Security: the address is only as strong as its WEAKER leaf (an
    attacker forges against whichever leaf is easier).
    """

    primary: CostProfile  # stateful
    secondary: CostProfile  # stateless
    path_bytes: float = 32.0

    kind = "dual-leaf"
    growth = None
    capacity = None

    @property
    def name(self) -> str:
        return f"{self.primary.name} + {self.secondary.name}"

    @property
    def source(self) -> str:
        return f"construction over [{self.primary.source}] and [{self.secondary.source}]"

    @property
    def onramp_candidate(self) -> bool:
        return self.primary.onramp_candidate or self.secondary.onramp_candidate

    def switch_point(self, policy: str) -> float:
        """Number of uses served by the stateful leaf (math.inf = never switch)."""
        p, s = self.primary, self.secondary
        extra_p = p.public_key_size if policy == REVEAL else 0.0
        target = s.signature_size + (s.public_key_size if policy == REVEAL else 0.0)
        if p.growth:
            g = p.growth
            if g.s_l + g.t + extra_p <= target:
                return math.inf
            # marginal size is non-decreasing in q: largest q with marginal(q) <= target
            lo, hi = 0, g.q_star + 1  # marginal(q_star + 1) is the stateless size > target
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if g.marginal(mid) + extra_p <= target:
                    lo = mid
                else:
                    hi = mid
            return lo
        if p.signature_size + extra_p <= target:
            return float(p.capacity) if p.capacity else math.inf
        return 0

    def cost(self, k: float, policy: str, state_lost: bool = False, rotate_every: int | None = None) -> float:
        """Auth bytes for one key used ``k`` times.

        ``rotate_every`` (registry only): the wallet registers a fresh stateful
        leaf every ``m`` uses, so it never reaches the switch point; the
        stateless leaf then only serves keys whose signing state was lost.
        """
        p, s = self.primary, self.secondary
        path = self.path_bytes if policy == REVEAL else 0.0
        if state_lost:  # stateful leaf unusable: every spend takes the stateless leaf
            if policy == REVEAL:
                return k * (s.signature_size + s.public_key_size + path)
            return s.public_key_size + k * s.signature_size
        if policy == REGISTER and rotate_every:
            full, rest = divmod(k, rotate_every)
            per_period = self.cost(rotate_every, policy)
            return full * per_period + (self.cost(rest, policy) if rest > 0 else 0.0)
        m = min(k, self.switch_point(policy))
        rest = max(0.0, k - m)
        if policy == REVEAL:
            return p.signature_bytes(m) + m * p.public_key_size + rest * (s.signature_size + s.public_key_size) + k * path
        # registry: stateful key registered up front, stateless key only once it is first needed
        return p.public_key_size + p.signature_bytes(m) + (s.public_key_size + rest * s.signature_size if rest else 0.0)

    def max_useful_rotation(self) -> int | None:
        """Longest rotation period worth searching under a registry (None: rotation n/a)."""
        sp = self.switch_point(REGISTER)
        if self.primary.growth:
            bound = self.primary.growth.q_star + 1
        elif self.primary.capacity:
            bound = self.primary.capacity
        else:
            return None
        return int(min(bound, sp + 1)) if not math.isinf(sp) else int(bound)


def dual_leaf_profiles(profiles: Sequence[CostProfile], path_bytes: float = 32.0) -> list[DualLeaf]:
    """Every (stateful, stateless) pairing among ``profiles``."""
    stateful = [p for p in profiles if p.kind in ("stateful-growing", "stateful-fixed")]
    stateless = [p for p in profiles if p.kind == "stateless"]
    return [DualLeaf(a, b, path_bytes) for a in stateful for b in stateless]


def key_cost(p: CostProfile | DualLeaf, k: float, policy: str, p_loss: float = 0.0,
             rotate_every: int | None = None) -> float:
    """Expected on-chain auth bytes for one key that signs ``k`` times."""
    if isinstance(p, DualLeaf):
        normal = p.cost(k, policy, rotate_every=rotate_every)
        return (1 - p_loss) * normal + (p_loss * p.cost(k, policy, state_lost=True) if p_loss else 0.0)
    normal = _normal_cost(p, k, policy, rotate_every)
    if p_loss == 0 or p.kind == "stateless":
        return normal
    fallback = _fallback_cost(p, k, policy)
    if math.isinf(fallback):
        return INFEASIBLE
    return (1 - p_loss) * normal + p_loss * fallback


# ------------------------------------------------------------- distribution

@dataclass(frozen=True)
class ReuseHistogram:
    """``keys[i]`` keys each signed ``uses[i]`` times (tail buckets may use mean uses)."""

    name: str
    source: str
    uses: tuple[float, ...]
    keys: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.uses or len(self.uses) != len(self.keys):
            raise ValueError("histogram needs equally long, non-empty uses/keys")
        if any(u < 1 for u in self.uses) or any(n < 0 for n in self.keys):
            raise ValueError("uses must be >= 1 and keys >= 0")

    @property
    def signatures(self) -> float:
        return sum(u * n for u, n in zip(self.uses, self.keys))

    @property
    def total_keys(self) -> float:
        return sum(self.keys)

    def share_of_signatures_above(self, k: float) -> float:
        return sum(u * n for u, n in zip(self.uses, self.keys) if u > k) / self.signatures


def load_histogram(path: Path) -> ReuseHistogram:
    """CSV ``uses,keys`` (one row per reuse count; a tail row may carry a mean ``uses``)."""
    rows = sorted(((float(r["uses"]), float(r["keys"])) for r in iter_rows(path)), key=lambda x: x[0])
    if not rows:
        raise ValueError(f"{path}: empty histogram")
    return ReuseHistogram(path.stem, f"trace:{path.name}", tuple(u for u, _ in rows), tuple(n for _, n in rows))


# ----------------------------------------------------------------- analysis

@dataclass(frozen=True)
class StrategyResult:
    policy: str
    strategy: str  # "single" | "two-class" | "oracle"
    schemes: str
    bytes_per_signature: float
    detail: str = ""


@dataclass
class ReuseReport:
    histogram: ReuseHistogram
    p_loss: float
    per_scheme: list[dict[str, object]] = field(default_factory=list)
    strategies: list[StrategyResult] = field(default_factory=list)
    per_bucket: list[dict[str, object]] = field(default_factory=list)


def rotation_candidates(bound: int, exhaustive: int = 1024) -> list[int]:
    """Rotation periods to search: all of 1..bound when small, else 1..64 plus a
    geometric grid (ratio 2^(1/4)) and ``bound`` itself."""
    if bound <= exhaustive:
        return list(range(1, bound + 1))
    grid = set(range(1, 65))
    x = 64.0
    while x < bound:
        x *= 2 ** 0.25
        grid.add(min(bound, round(x)))
    grid.add(bound)
    return sorted(grid)


def _rotation_bound(p: CostProfile | DualLeaf) -> int | None:
    if isinstance(p, DualLeaf):
        return p.max_useful_rotation()
    # beyond q* every further signature is a flat fallback, so longer periods cannot help
    return p.growth.q_star + 1 if p.growth else None


def _best_rotation(p: CostProfile | DualLeaf, h: ReuseHistogram, p_loss: float) -> int | None:
    """Registry policy: rotation period minimising total cost (growing schemes and dual-leaves)."""
    bound = _rotation_bound(p)
    if not bound:
        return None
    best_m, best = None, INFEASIBLE
    for m in rotation_candidates(bound):
        total = sum(n * key_cost(p, u, REGISTER, p_loss, m) for u, n in zip(h.uses, h.keys))
        if total < best:
            best_m, best = m, total
    return best_m


def analyse(profiles: Sequence[CostProfile], h: ReuseHistogram, p_loss: float = 0.0,
            policies: Iterable[str] = (REVEAL, REGISTER), duals: Sequence[DualLeaf] = ()) -> ReuseReport:
    """Strategies: ``single``/``two-class``/``oracle`` over the plain ``profiles``, plus
    ``dual-leaf``: the best single *address type* from ``duals`` (needs no reuse prediction)."""
    report = ReuseReport(h, p_loss)
    sigs = h.signatures
    for policy in policies:
        if duals:
            d_rot = {d.name: _best_rotation(d, h, p_loss) if policy == REGISTER else None for d in duals}
            dual_totals = {d.name: sum(n * key_cost(d, u, policy, p_loss, d_rot[d.name])
                                       for u, n in zip(h.uses, h.keys)) for d in duals}
            for d in duals:
                report.per_scheme.append({
                    "histogram": h.name, "policy": policy, "p_loss": p_loss, "algorithm": d.name, "kind": d.kind,
                    "source": d.source, "rotation_period": d_rot[d.name] or "",
                    "bytes_per_signature": round(dual_totals[d.name] / sigs, 2), "infeasible_signature_share": 0.0,
                })
            best_d = min(duals, key=lambda d: dual_totals[d.name])
            q_s, m = best_d.switch_point(policy), d_rot[best_d.name]
            if m:
                detail = (f"stateful leaf rotated every {m} uses; stateless leaf only after state loss; "
                          "no prediction needed")
            elif math.isinf(q_s):
                detail = "stateful leaf for every use"
            else:
                detail = f"stateful leaf for a key's first {q_s:g} uses, then stateless; no prediction needed"
            report.strategies.append(StrategyResult(policy, "dual-leaf", best_d.name,
                                                    dual_totals[best_d.name] / sigs, detail))

        rotation = {p.name: _best_rotation(p, h, p_loss) if policy == REGISTER else None for p in profiles}
        # cost[p][i]: expected bytes for all keys in bucket i under scheme p
        cost = {p.name: [n * key_cost(p, u, policy, p_loss, rotation[p.name]) for u, n in zip(h.uses, h.keys)]
                for p in profiles}

        for p in profiles:
            total = sum(cost[p.name])
            infeasible_share = sum(u * n for u, n, c in zip(h.uses, h.keys, cost[p.name]) if math.isinf(c)) / sigs
            report.per_scheme.append({
                "histogram": h.name, "policy": policy, "p_loss": p_loss, "algorithm": p.name, "kind": p.kind,
                "source": p.source, "rotation_period": rotation[p.name] or "",
                "bytes_per_signature": "" if math.isinf(total) else round(total / sigs, 2),
                "infeasible_signature_share": round(infeasible_share, 6),
            })

        feasible = [p for p in profiles if not math.isinf(sum(cost[p.name]))]
        if feasible:
            best = min(feasible, key=lambda p: sum(cost[p.name]))
            report.strategies.append(StrategyResult(policy, "single", best.name, sum(cost[best.name]) / sigs))

        # oracle: best scheme for each reuse bucket
        winners = []
        for i, (u, n) in enumerate(zip(h.uses, h.keys)):
            w = min(profiles, key=lambda p: (cost[p.name][i], p.name))
            winners.append(w)
            report.per_bucket.append({"policy": policy, "uses": u, "keys": n, "winner": w.name,
                                      "winner_bytes_per_signature": round(cost[w.name][i] / (u * n), 2) if n else ""})
        oracle_total = sum(cost[w.name][i] for i, w in enumerate(winners))
        used = ", ".join(dict.fromkeys(w.name for w in winners))
        report.strategies.append(StrategyResult(policy, "oracle", used, oracle_total / sigs))

        # two-class: A for buckets [0..t], B for the rest
        best_two: tuple[float, str, str, float] | None = None
        suffix = {}  # suffix[p][t] = cost of buckets t.. under p, O(P*B) instead of O(P*B^2)
        for p in profiles:
            acc, out = 0.0, [0.0] * (len(h.uses) + 1)
            for i in range(len(h.uses) - 1, -1, -1):
                acc += cost[p.name][i]
                out[i] = acc
            suffix[p.name] = out
        for a in profiles:
            prefix = 0.0
            for t in range(len(h.uses) - 1):
                prefix += cost[a.name][t]
                if math.isinf(prefix):
                    break
                for b in profiles:
                    total = prefix + suffix[b.name][t + 1]  # b == a reproduces the single scheme
                    if not math.isinf(total) and (best_two is None or total < best_two[0] - 1e-9):
                        best_two = (total, a.name, b.name, h.uses[t])
        if best_two:
            total, a_name, b_name, threshold = best_two
            if a_name == b_name:
                report.strategies.append(StrategyResult(policy, "two-class", a_name, total / sigs,
                                                        "no split beats the best single scheme"))
            else:
                report.strategies.append(StrategyResult(policy, "two-class", f"{a_name} | {b_name}", total / sigs,
                                                        f"{a_name} for keys used <= {threshold:g} times"))
    return report


def cost_curve(profiles: Sequence[CostProfile], policy: str, max_uses: int = 100_000,
               points: int = 120, p_loss: float = 0.0) -> list[dict[str, object]]:
    """Bytes per signature for one key used k times (k log-spaced), independent of any data."""
    rows = []
    seen: set[int] = set()
    for i in range(points + 1):
        k = round(max_uses ** (i / points))
        if k in seen:
            continue
        seen.add(k)
        row: dict[str, object] = {"policy": policy, "uses": k}
        for p in profiles:
            c = key_cost(p, k, policy, p_loss)
            bound = _rotation_bound(p)
            if policy == REGISTER and bound:  # a registry wallet rotates optimally
                c = min(c, *(key_cost(p, k, policy, p_loss, m) for m in rotation_candidates(min(k, bound))))
            row[p.name] = "" if math.isinf(c) else round(c / k, 2)
        rows.append(row)
    return rows
