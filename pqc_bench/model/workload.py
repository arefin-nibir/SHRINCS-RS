"""Transaction workloads: either measured from chain traces or explicitly assumed.

A :class:`Workload` captures exactly the transaction properties that decide
how signature/public-key bytes reach the ledger:

* ``signatures_per_tx`` - inputs per tx (UTXO) or 1 (account model)
* ``nonauth_bytes_per_tx`` - tx bytes that are *not* signatures/public keys
* ``new_key_fraction`` - share of signatures made by a key never seen on-chain
  before. In a registry-based account model this is the share of txs that
  must carry the full public key.

Every workload records its ``source``, so result files show what is measured
and what is assumed.

Memory budget
-------------
The study is designed to run on a ~4 GB WSL machine:

* **Summary traces (recommended)**: aggregate in BigQuery and download one row
  per period (a few KB). Each row becomes a workload, so the model is
  evaluated per period (time-stability analysis for free).
* **Raw traces** are streamed with running statistics: O(1) memory for UTXO
  traces and nonce-based account traces. The ``sender`` fallback needs one
  8-byte digest per distinct sender (~70 B each in a Python set, so ~1 GB per
  15M senders). Prefer ``nonce``.

Formats (CSV; see docs/TRACES.md for the queries that produce them):

Summary   period, n_tx, signatures_per_tx, nonauth_mean, nonauth_sd [, new_key_fraction]
UTXO raw  input_count, total_bytes, auth_bytes
Acct raw  nonce, total_bytes, auth_bytes   |   sender, total_bytes, auth_bytes
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, replace
from pathlib import Path

from ..stats import RunningStats
from ..storage import iter_rows


@dataclass(frozen=True)
class Workload:
    name: str
    source: str
    signatures_per_tx: float
    nonauth_bytes_per_tx: float
    new_key_fraction: float = 1.0
    sample_size: int | None = None
    nonauth_ci95: float | None = None  # half-width of the 95% CI of the mean

    def __post_init__(self) -> None:
        if self.signatures_per_tx <= 0:
            raise ValueError("signatures_per_tx must be > 0")
        if self.nonauth_bytes_per_tx < 0:
            raise ValueError("nonauth_bytes_per_tx must be >= 0")
        if not 0.0 <= self.new_key_fraction <= 1.0:
            raise ValueError("new_key_fraction must be within [0, 1]")

    def with_new_key_fraction(self, f: float) -> Workload:
        return replace(self, new_key_fraction=f)


def _ci95(sd: float, n: int) -> float | None:
    return 1.96 * sd / math.sqrt(n) if n > 1 else None


def _nonauth(row: dict[str, str], path: Path, line: int) -> float:
    value = float(row["total_bytes"]) - float(row["auth_bytes"])
    if value < 0:
        raise ValueError(f"{path}:{line}: auth_bytes exceeds total_bytes")
    return value


def _header(path: Path) -> set[str]:
    first = next(iter_rows(path), None)
    if first is None:
        raise ValueError(f"{path}: empty trace")
    return set(first)


def _load_summary(path: Path, kind: str, fixed_signatures: float | None) -> list[Workload]:
    out = []
    for row in iter_rows(path):
        n = int(row["n_tx"])
        f = row.get("new_key_fraction") or ""
        out.append(Workload(
            name=f"{kind}:{row['period']}",
            source=f"trace-summary:{path.name}",
            signatures_per_tx=fixed_signatures or float(row["signatures_per_tx"]),
            nonauth_bytes_per_tx=float(row["nonauth_mean"]),
            new_key_fraction=float(f) if f and kind == "account" else 1.0,
            sample_size=n,
            nonauth_ci95=_ci95(float(row["nonauth_sd"]), n),
        ))
    return out


def utxo_workloads_from_trace(path: Path) -> list[Workload]:
    """One workload per period (summary file) or one for the whole raw trace."""
    if "n_tx" in _header(path):
        return _load_summary(path, "utxo", None)
    inputs, nonauth = RunningStats(), RunningStats()
    for line, row in enumerate(iter_rows(path), start=2):
        inputs.add(float(row["input_count"]))
        nonauth.add(_nonauth(row, path, line))
    return [Workload(f"utxo:{path.stem}", f"trace:{path.name}", inputs.mean, nonauth.mean,
                     1.0, nonauth.n, nonauth.ci95)]


def account_workloads_from_trace(path: Path) -> list[Workload]:
    cols = _header(path)
    if "n_tx" in cols:
        return _load_summary(path, "account", 1.0)
    if "nonce" in cols:
        def is_new(row: dict[str, str]) -> bool:
            return int(row["nonce"]) == 0
    elif "sender" in cols:
        seen: set[int] = set()

        def is_new(row: dict[str, str]) -> bool:
            key = int.from_bytes(hashlib.blake2b(row["sender"].encode(), digest_size=8).digest(), "big")
            if key in seen:
                return False
            seen.add(key)
            return True
    else:
        raise ValueError(f"{path}: account trace needs a 'nonce' or 'sender' column")

    nonauth, new = RunningStats(), 0
    for line, row in enumerate(iter_rows(path), start=2):
        nonauth.add(_nonauth(row, path, line))
        new += is_new(row)
    return [Workload(f"account:{path.stem}", f"trace:{path.name}", 1.0, nonauth.mean,
                     new / nonauth.n, nonauth.n, nonauth.ci95)]


#: Reproduces the original study's assumptions (1 signature, 150 B payload).
NAIVE = Workload("naive-150B", "assumed", signatures_per_tx=1.0, nonauth_bytes_per_tx=150.0)
