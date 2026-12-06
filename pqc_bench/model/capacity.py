"""Throughput, validation cost and growth for each (scenario, scheme) pair.

Transactions per block are limited by two things, and the smaller limit
applies:

  size bound    = block_capacity / capacity_units_per_tx
  verify bound  = validation_budget_s * 1e6 * verify_cores / (signatures_per_tx * verify_us)

The verification bound decides throughput only on fast or wide chains, but the
model reports which limit applies instead of assuming size always does.
"""

from __future__ import annotations

from dataclasses import dataclass

from .ledger import LedgerModel, TxFootprint, footprint
from .schemes import SchemeProfile
from .workload import Workload

SECONDS_PER_YEAR = 365.25 * 24 * 3600


@dataclass(frozen=True)
class ChainParams:
    name: str
    block_capacity: float  # in capacity units (bytes, or vbytes under SegWit)
    block_interval_s: float
    verify_cores: int = 1
    validation_budget_s: float | None = None  # None => the whole block interval
    source: str = "assumed"  # "protocol" for consensus constants

    @property
    def budget_s(self) -> float:
        return self.validation_budget_s if self.validation_budget_s is not None else self.block_interval_s


@dataclass(frozen=True)
class Scenario:
    name: str
    ledger: LedgerModel
    chain: ChainParams
    workload: Workload


@dataclass(frozen=True)
class CapacityResult:
    scenario: Scenario
    scheme: SchemeProfile
    fp: TxFootprint
    tx_per_block: int
    binding: str  # "size" | "verification"
    relative_tps: float | None

    @property
    def tps(self) -> float:
        return self.tx_per_block / self.scenario.chain.block_interval_s

    @property
    def block_validation_ms(self) -> float:
        c = self.scenario.chain
        return self.tx_per_block * self.fp.signatures * self.scheme.verify_us / c.verify_cores / 1000

    @property
    def ledger_gb_per_year(self) -> float:
        return self.tps * self.fp.history_bytes * SECONDS_PER_YEAR / 1e9

    @property
    def state_gb_per_year(self) -> float:
        return self.tps * self.fp.state_bytes * SECONDS_PER_YEAR / 1e9

    def to_row(self) -> dict[str, object]:
        s, w = self.scenario, self.scenario.workload
        return {
            "scenario": s.name,
            "ledger": s.ledger.name,
            "workload": w.name,
            "workload_source": w.source,
            "chain_source": s.chain.source,
            "algorithm": self.scheme.name,
            "status": self.scheme.status,
            "key_recovered": self.fp.key_recovered,
            "signatures_per_tx": round(self.fp.signatures, 4),
            "new_key_fraction": round(w.new_key_fraction, 4),
            "auth_bytes_per_tx": round(self.fp.auth_bytes, 1),
            "history_bytes_per_tx": round(self.fp.history_bytes, 1),
            "capacity_units_per_tx": round(self.fp.capacity_units(s.ledger), 1),
            "state_bytes_per_tx": round(self.fp.state_bytes, 1),
            "tx_per_block": self.tx_per_block,
            "tps": round(self.tps, 3),
            "relative_tps": "" if self.relative_tps is None else round(self.relative_tps, 4),
            "binding_constraint": self.binding,
            "block_validation_ms": round(self.block_validation_ms, 2),
            "ledger_gb_per_year": round(self.ledger_gb_per_year, 2),
            "state_gb_per_year": round(self.state_gb_per_year, 2),
        }


def _tx_per_block(scenario: Scenario, scheme: SchemeProfile, fp: TxFootprint) -> tuple[int, str]:
    chain = scenario.chain
    size_bound = chain.block_capacity / fp.capacity_units(scenario.ledger)
    verify_bound = chain.budget_s * 1e6 * chain.verify_cores / (fp.signatures * scheme.verify_us)
    if verify_bound < size_bound:
        return int(verify_bound), "verification"
    return int(size_bound), "size"


def evaluate(scenario: Scenario, schemes: list[SchemeProfile], baseline: str) -> list[CapacityResult]:
    partial = []
    for scheme in schemes:
        fp = footprint(scheme, scenario.workload, scenario.ledger)
        partial.append((scheme, fp, *_tx_per_block(scenario, scheme, fp)))
    base = next((n for s, _, n, _ in partial if s.name == baseline), None)
    return [
        CapacityResult(scenario, s, fp, n, binding, n / base if base else None)
        for s, fp, n, binding in partial
    ]
