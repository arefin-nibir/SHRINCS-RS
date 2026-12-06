"""Summary statistics for timing samples."""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass


class RunningStats:
    """Welford's online mean/variance: constant memory over any stream length."""

    __slots__ = ("n", "mean", "_m2")

    def __init__(self) -> None:
        self.n, self.mean, self._m2 = 0, 0.0, 0.0

    def add(self, x: float) -> None:
        self.n += 1
        delta = x - self.mean
        self.mean += delta / self.n
        self._m2 += delta * (x - self.mean)

    @property
    def sd(self) -> float:
        return math.sqrt(self._m2 / (self.n - 1)) if self.n > 1 else 0.0

    @property
    def ci95(self) -> float | None:
        return 1.96 * self.sd / math.sqrt(self.n) if self.n > 1 else None


@dataclass(frozen=True)
class TimingStats:
    """Timing summary in microseconds."""

    mean_us: float
    median_us: float
    stdev_us: float
    min_us: float
    max_us: float
    p95_us: float
    samples: int

    @classmethod
    def from_ns(cls, samples_ns: Sequence[int]) -> TimingStats:
        if not samples_ns:
            raise ValueError("no timing samples")
        us = sorted(s / 1_000 for s in samples_ns)
        n = len(us)
        return cls(
            mean_us=statistics.fmean(us),
            median_us=statistics.median(us),
            stdev_us=statistics.stdev(us) if n > 1 else 0.0,
            min_us=us[0],
            max_us=us[-1],
            p95_us=statistics.quantiles(us, n=20, method="inclusive")[-1] if n > 1 else us[0],
            samples=n,
        )

    def as_dict(self, prefix: str) -> dict[str, float | int]:
        """Flatten for CSV, e.g. ``{"sign_mean_us": ...}`` (sample count omitted)."""
        return {f"{prefix}_{k}": v for k, v in asdict(self).items() if k != "samples"}
