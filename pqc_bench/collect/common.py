"""Shared pieces for trace collectors: key counting and output files."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from ..stats import RunningStats
from ..storage import write_rows

EXACT_USES_LIMIT = 2000  # exact histogram rows up to here; one mean-valued tail row beyond


class KeyCounter:
    """Counts uses per key, holding an 8-byte digest per key (not the key) to bound memory.

    The chance of two distinct keys sharing a 64-bit digest is negligible at
    the 10^7-key scale this tool targets (~10^-5).
    """

    def __init__(self) -> None:
        self._counts: Counter[int] = Counter()

    def add(self, key: bytes | str) -> None:
        data = key.encode() if isinstance(key, str) else key
        self._counts[int.from_bytes(hashlib.blake2b(data, digest_size=8).digest(), "big")] += 1

    def __len__(self) -> int:
        return len(self._counts)

    def histogram_rows(self, limit: int = EXACT_USES_LIMIT) -> list[dict[str, object]]:
        by_uses = Counter(self._counts.values())
        rows: list[dict[str, object]] = [{"uses": u, "keys": n} for u, n in sorted(by_uses.items()) if u <= limit]
        tail_keys = sum(n for u, n in by_uses.items() if u > limit)
        if tail_keys:
            tail_uses = sum(u * n for u, n in by_uses.items() if u > limit)
            rows.append({"uses": round(tail_uses / tail_keys, 3), "keys": tail_keys})
        return rows


def checkpoint_plan(n_blocks: int, checkpoints: Sequence[int]) -> dict[int, Callable[[Path], Path]]:
    """Map 'blocks processed' -> output directory for that snapshot.

    No checkpoints: one snapshot in ``out_dir`` itself. With checkpoints, each
    snapshot (including the final one) goes to ``out_dir/<n>blk``.
    """
    if any(c < 1 or c > n_blocks for c in checkpoints):
        raise ValueError(f"checkpoints must be within 1..{n_blocks}")
    if not checkpoints:
        return {n_blocks: lambda d: d}
    return {n: (lambda d, n=n: d / f"{n}blk") for n in sorted({*checkpoints, n_blocks})}


def summary_row(period: str, signatures: RunningStats, nonauth: RunningStats,
                new_key_fraction: float | None = None) -> dict[str, object]:
    row: dict[str, object] = {
        "period": period,
        "n_tx": nonauth.n,
        "signatures_per_tx": round(signatures.mean, 6),
        "nonauth_mean": round(nonauth.mean, 3),
        "nonauth_sd": round(nonauth.sd, 3),
    }
    if new_key_fraction is not None:
        row["new_key_fraction"] = round(new_key_fraction, 8)
    return row


def write_outputs(out_dir: Path, prefix: str, summary: dict[str, object], keys: KeyCounter,
                  meta: Mapping[str, object]) -> list[Path]:
    paths = [
        write_rows(out_dir / f"{prefix}_summary.csv", [summary]),
        write_rows(out_dir / f"{prefix}_reuse.csv", keys.histogram_rows()),
    ]
    meta_path = out_dir / f"{prefix}_collect_meta.json"
    meta_path.write_text(json.dumps({
        "collected_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "distinct_keys": len(keys),
        **meta,
    }, indent=2), encoding="utf-8")
    return paths + [meta_path]
