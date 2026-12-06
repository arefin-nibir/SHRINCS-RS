"""Reading/writing result files (CSV + environment metadata JSON)."""

from __future__ import annotations

import csv
import json
import platform
import sys
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path


def write_rows(path: Path, rows: Iterable[Mapping[str, object]]) -> Path:
    rows = list(rows)
    if not rows:
        raise ValueError(f"refusing to write empty result file {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found")
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def iter_rows(path: Path) -> Iterator[dict[str, str]]:
    """Stream rows one at a time (constant memory, for multi-GB traces)."""
    if not path.exists():
        raise FileNotFoundError(f"{path} not found")
    with path.open(newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def peak_rss_mb() -> float | None:
    """Peak resident memory of this process (Linux/macOS), for reproducibility claims."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


def write_environment(path: Path, implementations: Mapping[str, str], extra: Mapping[str, object]) -> Path:
    """Record the machine/library context so results are reproducible."""
    info = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "peak_rss_mb": peak_rss_mb(),
        "implementations": dict(implementations),
        **extra,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, indent=2), encoding="utf-8")
    return path
