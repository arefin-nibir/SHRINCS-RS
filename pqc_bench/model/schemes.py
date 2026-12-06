"""Signature-scheme parameters as seen by the ledger model.

Profiles come from the measured benchmark CSV, so the model never uses
hand-typed sizes or timings.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..storage import read_rows


@dataclass(frozen=True)
class SchemeProfile:
    name: str
    signature_size: float  # mean bytes (Falcon / DER-ECDSA vary)
    public_key_size: int
    verify_us: float  # median single-signature verification time
    status: str = ""
    recoverable_signature_size: int | None = None  # set => public key recoverable from signature
    nist_level: int | None = None
    quantum_safe: bool = True
    signatures_per_key: int | None = None  # stateful capacity; None = unlimited

    @property
    def key_recoverable(self) -> bool:
        return self.recoverable_signature_size is not None


def profile_from_row(row: dict[str, str]) -> SchemeProfile:
    recoverable = row.get("recoverable_signature_size") or ""
    level = row.get("nist_level") or ""
    capacity = row.get("signatures_per_key") or ""
    qsafe = row.get("quantum_safe")
    return SchemeProfile(
        name=row["algorithm"],
        signature_size=float(row["signature_size_mean"]),
        public_key_size=int(row["public_key_size"]),
        verify_us=float(row["verify_median_us"]),
        status=row.get("status", ""),
        recoverable_signature_size=int(recoverable) if recoverable else None,
        nist_level=int(level) if level else None,
        # older CSVs lack the column: there, only classical schemes had no NIST level
        quantum_safe=(qsafe == "True") if qsafe is not None else bool(level),
        signatures_per_key=int(capacity) if capacity else None,
    )


def load_profiles(benchmark_csv: Path) -> list[SchemeProfile]:
    return [profile_from_row(r) for r in read_rows(benchmark_csv)]
