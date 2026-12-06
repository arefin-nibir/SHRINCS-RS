"""All tunable parameters in one place."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BenchmarkConfig:
    message: bytes = b"Post Quantum Blockchain Research"
    trials: int = 100  # timed iterations per operation
    warmup: int = 5  # untimed iterations per operation (caches, lazy init)

    def __post_init__(self) -> None:
        if self.trials < 1:
            raise ValueError("trials must be >= 1")
        if self.warmup < 0:
            raise ValueError("warmup must be >= 0")


@dataclass(frozen=True)
class OutputPaths:
    root: Path = Path("results")

    @property
    def benchmark_csv(self) -> Path:
        return self.root / "benchmark_results.csv"

    @property
    def model_capacity_csv(self) -> Path:
        return self.root / "model_capacity.csv"

    @property
    def model_crossover_csv(self) -> Path:
        return self.root / "model_crossover.csv"

    @property
    def model_sweep_csv(self) -> Path:
        return self.root / "model_sweep.csv"

    @property
    def model_migration_csv(self) -> Path:
        return self.root / "model_migration.csv"

    @property
    def reuse_curve_csv(self) -> Path:
        return self.root / "model_reuse_curve.csv"

    @property
    def reuse_schemes_csv(self) -> Path:
        return self.root / "model_reuse_schemes.csv"

    @property
    def reuse_strategies_csv(self) -> Path:
        return self.root / "model_reuse_strategies.csv"

    @property
    def reuse_buckets_csv(self) -> Path:
        return self.root / "model_reuse_buckets.csv"

    @property
    def metadata_json(self) -> Path:
        return self.root / "environment.json"

    @property
    def charts_dir(self) -> Path:
        return self.root / "charts"
