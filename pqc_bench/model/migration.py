"""How long it takes to move quantum-exposed outputs to PQ-protected ones.

Each exposed output must be spent once by a classical (baseline) signature
into a PQ-protected output. If migration traffic may use ``block_share`` of
every block:

    blocks = outputs * units_per_migrated_output / (block_share * block_capacity)

``units_per_migrated_output`` is the baseline per-input capacity cost taken
from the scenario's workload, so batching behaviour seen in the trace carries
over.
"""

from __future__ import annotations

from dataclasses import dataclass

from .capacity import Scenario
from .ledger import footprint
from .schemes import SchemeProfile


@dataclass(frozen=True)
class MigrationEstimate:
    scenario: str
    outputs: int
    block_share: float
    units_per_output: float
    blocks: float
    days: float

    def to_row(self) -> dict[str, object]:
        return {
            "scenario": self.scenario,
            "outputs_to_migrate": self.outputs,
            "block_share": self.block_share,
            "capacity_units_per_output": round(self.units_per_output, 2),
            "blocks": round(self.blocks, 1),
            "days": round(self.days, 2),
        }


def estimate_migration(scenario: Scenario, baseline: SchemeProfile, outputs: int,
                       block_share: float) -> MigrationEstimate:
    if not 0 < block_share <= 1:
        raise ValueError("block_share must be in (0, 1]")
    if outputs < 0:
        raise ValueError("outputs must be >= 0")
    fp = footprint(baseline, scenario.workload, scenario.ledger)
    per_output = fp.capacity_units(scenario.ledger) / scenario.workload.signatures_per_tx
    blocks = outputs * per_output / (block_share * scenario.chain.block_capacity)
    return MigrationEstimate(
        scenario=scenario.name,
        outputs=outputs,
        block_share=block_share,
        units_per_output=per_output,
        blocks=blocks,
        days=blocks * scenario.chain.block_interval_s / 86_400,
    )
