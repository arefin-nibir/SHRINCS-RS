"""Ledger-aware, trace-driven model of PQ signature cost on blockchains.

    schemes    measured scheme profiles (from benchmark CSV)
    workload   transaction workloads (from chain traces, or explicitly assumed)
    ledger     how a ledger design maps signatures/keys to bytes
    capacity   throughput (size vs verification bound), ledger/state growth
    crossover  closed-form "which scheme wins at which key-reuse level"
    migration  time to migrate exposed outputs
    reuse      per-key reuse distribution model incl. stateful (XMSS/LMS/SHRINCS) schemes
    scenarios  preset ledgers/chains
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .capacity import CapacityResult, ChainParams, Scenario, evaluate
from .crossover import EnvelopeSegment, lower_envelope, sweep
from .ledger import LedgerModel, PubkeyPolicy, footprint
from .migration import MigrationEstimate, estimate_migration
from .reuse import (
    REGISTER,
    REVEAL,
    CostProfile,
    DualLeaf,
    ReuseHistogram,
    ReuseReport,
    analyse,
    attach_fallback,
    cost_curve,
    dual_leaf_profiles,
    from_scheme,
    legacy_shrincs_profile,
    load_histogram,
    spec_profiles,
)
from .shrincs import LeafSchedule, bip_profiles, reuse_shaped, reuse_shaped_profile, stateful_size
from .scenarios import CHAINS, LEDGERS, build_scenarios
from .schemes import SchemeProfile, load_profiles
from .workload import NAIVE, Workload, account_workloads_from_trace, utxo_workloads_from_trace


@dataclass
class ModelReport:
    capacity: list[CapacityResult]
    envelopes: dict[float, list[EnvelopeSegment]]  # keyed by state_weight
    sweep: list[dict[str, object]]
    migration: list[MigrationEstimate] = field(default_factory=list)


def run_model(profiles: Sequence[SchemeProfile], scenarios: Sequence[Scenario], baseline: str,
              state_weights: Sequence[float] = (0.0,), migrate_outputs: int | None = None,
              block_share: float = 0.1) -> ModelReport:
    capacity = [r for s in scenarios for r in evaluate(s, list(profiles), baseline)]
    pq = [p for p in profiles if p.quantum_safe]
    envelopes = {w: lower_envelope(pq, w) for w in state_weights}

    migration = []
    base = next((p for p in profiles if p.name == baseline), None)
    if migrate_outputs and base:
        migration = [estimate_migration(s, base, migrate_outputs, block_share)
                     for s in scenarios if s.ledger.kind == "utxo"]
    return ModelReport(capacity, envelopes, sweep(pq, state_weights[0]), migration)


__all__ = [
    "CHAINS", "LEDGERS", "NAIVE", "REGISTER", "REVEAL",
    "CostProfile", "DualLeaf", "ReuseHistogram", "dual_leaf_profiles", "ReuseReport", "analyse", "attach_fallback", "cost_curve",
    "from_scheme", "load_histogram", "spec_profiles", "legacy_shrincs_profile",
    "LeafSchedule", "bip_profiles", "reuse_shaped", "reuse_shaped_profile", "stateful_size",
    "CapacityResult", "ChainParams", "EnvelopeSegment", "LedgerModel", "MigrationEstimate",
    "ModelReport", "PubkeyPolicy", "Scenario", "SchemeProfile", "Workload",
    "account_workloads_from_trace", "build_scenarios", "estimate_migration", "evaluate",
    "footprint", "load_profiles", "lower_envelope", "run_model", "sweep", "utxo_workloads_from_trace",
]
