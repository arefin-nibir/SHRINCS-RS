"""Charts built from the CSV result files (so they can be regenerated alone)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless: write PNGs, never open a window
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .storage import read_rows  # noqa: E402

PALETTE = {
    "ECDSA-secp256k1": "#4C72B0",
    "ECDSA-P256": "#64B5CD",
    "ML-DSA-44": "#55A868",
    "Falcon-512": "#C44E52",
    "Falcon-padded-512": "#E17C7F",
    "SPHINCS+-SHA2-128f": "#8172B2",
    "SPHINCS+-SHA2-128s": "#B3A6DA",
    "SLH-DSA-SHA2-128f": "#8172B2",
    "SLH-DSA-SHA2-128s": "#B3A6DA",
    "MAYO-1": "#CCB974",
    "MAYO-2": "#937860",
    "SNOVA-24-5-4": "#DD8452",
    "UOV-Ip-pkc": "#DA8BC3",
    "XMSS-SHA2_10_192": "#2CA02C",
    "XMSS-SHA2_10_256": "#98DF8A",
    "LMS_SHA256_H5_W8": "#17BECF",
    "SHRINCS-UXMSS": "#111111",
    "SHRINCS-BXMSS-20": "#555555",
    "SHRINCS-Delving-2025": "#999999",
}
_FALLBACK = ["#8C8C8C", "#17BECF", "#BCBD22", "#7F7F7F"]


def _colors(labels: Sequence[str]) -> list[str]:
    extra = iter(_FALLBACK * 8)
    return [PALETTE.get(label) or next(extra) for label in labels]


def _annotate(ax, bars, values, fmt: str, size: int = 7) -> None:
    for b, v in zip(bars, values):
        ax.annotate(fmt.format(v), (b.get_x() + b.get_width() / 2, b.get_height()),
                    xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=size)


def _save(fig, path: Path) -> Path:
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


# ---------------------------------------------------------------- benchmark

def plot_speed(bench: list[dict[str, str]], out: Path) -> Path:
    labels = [r["algorithm"] for r in bench]
    fig, axes = plt.subplots(1, 3, figsize=(max(15, 1.6 * len(labels) * 3 / 2), 5.2))
    for ax, op, title in zip(axes, ("keygen", "sign", "verify"), ("Key Generation", "Signing", "Verification")):
        median = np.array([float(r[f"{op}_median_us"]) for r in bench])
        low = median - np.array([float(r[f"{op}_min_us"]) for r in bench])
        high = np.array([float(r[f"{op}_p95_us"]) for r in bench]) - median
        bars = ax.bar(labels, median, color=_colors(labels), yerr=[low, high], capsize=2, ecolor="#333")
        _annotate(ax, bars, median, "{:,.0f}")
        ax.set_yscale("log")
        ax.set_title(title, fontweight="bold")
        ax.set_ylabel("Time (µs, log scale)")
        ax.tick_params(axis="x", rotation=60, labelsize=8)
    fig.suptitle("Signature Algorithm Speed — median, whiskers min…p95 (lower is better)",
                 fontsize=13, fontweight="bold")
    return _save(fig, out / "chart_speed.png")


def plot_sizes(bench: list[dict[str, str]], out: Path) -> Path:
    labels = [r["algorithm"] for r in bench]
    series = {
        "Signature": [float(r["signature_size_mean"]) for r in bench],
        "Public key": [float(r["public_key_size"]) for r in bench],
        "Secret key": [float(r["secret_key_size"]) for r in bench],
    }
    x = np.arange(len(labels))
    width = 0.8 / len(series)
    fig, ax = plt.subplots(figsize=(max(10, 1.2 * len(labels)), 5.5))
    for i, (name, values) in enumerate(series.items()):
        bars = ax.bar(x + (i - (len(series) - 1) / 2) * width, values, width, label=name,
                      color=["#4C72B0", "#DD8452", "#8C8C8C"][i])
        _annotate(ax, bars, values, "{:,.0f}", size=6)
    ax.set_xticks(x, labels, rotation=30, ha="right")
    ax.set_yscale("log")
    ax.set_ylabel("Bytes (log scale)")
    ax.set_title("Key and Signature Sizes (lower is better)", fontweight="bold")
    ax.legend()
    return _save(fig, out / "chart_sizes.png")


# -------------------------------------------------------------------- model

def plot_crossover(sweep: list[dict[str, str]], envelope: list[dict[str, str]], out: Path) -> Path:
    """Auth bytes per signature vs new-key fraction, with the winner regions shaded."""
    f = np.array([float(r["new_key_fraction"]) for r in sweep])
    schemes = [k for k in sweep[0] if k != "new_key_fraction"]
    fig, ax = plt.subplots(figsize=(11, 6))
    for name, color in zip(schemes, _colors(schemes)):
        ax.plot(f, [float(r[name]) for r in sweep], label=name, color=color, lw=1.8)

    lam = envelope[0]["state_weight"] if envelope else "0"
    for seg in (e for e in envelope if e["state_weight"] == lam):
        lo, hi = float(seg["f_start"]), float(seg["f_end"])
        lo = max(lo, f[0])
        ax.axvspan(lo, hi, color=PALETTE.get(seg["winner"], "#ccc"), alpha=0.15)
        ax.axvline(hi, color="#555", lw=0.6, ls=":")
        label = f'{seg["winner"]}\n{lo:.2g}–{hi:.2g}'
        ax.text(np.sqrt(lo * hi), 0.97, label, transform=ax.get_xaxis_transform(),
                ha="center", va="top", fontsize=8, fontweight="bold")
    ax.set_yscale("log")
    ax.set_xscale("log")
    ax.set_xlim(f[0], 1)
    ax.set_xlabel("New-key fraction f, log scale  (small = keys reused & registered  …  1 = key revealed every tx / UTXO)")
    ax.set_ylabel("On-chain auth bytes per signature (log)")
    ax.set_title(f"No universal winner: cheapest PQ scheme depends on key reuse (λ={lam})", fontweight="bold")
    ax.legend(fontsize=8, ncol=2, loc="lower right")
    ax.grid(alpha=0.3, which="both")
    return _save(fig, out / "chart_crossover.png")


def plot_relative_tps(capacity: list[dict[str, str]], out: Path) -> Path:
    scenarios = list(dict.fromkeys(r["scenario"] for r in capacity))
    algos = list(dict.fromkeys(r["algorithm"] for r in capacity))
    lookup = {(r["scenario"], r["algorithm"]): r["relative_tps"] for r in capacity}
    x = np.arange(len(algos))
    width = 0.8 / len(scenarios)
    fig, ax = plt.subplots(figsize=(max(11, 1.3 * len(algos)), 5.5))
    cmap = plt.get_cmap("tab10" if len(scenarios) <= 10 else "tab20")
    for i, scn in enumerate(scenarios):
        color = cmap(i % cmap.N)
        vals = [float(lookup.get((scn, a)) or "nan") * 100 for a in algos]
        ax.bar(x + (i - (len(scenarios) - 1) / 2) * width, vals, width, label=scn, color=color)
    ax.set_xticks(x, algos, rotation=30, ha="right")
    ax.set_yscale("log")
    ax.set_ylabel("Throughput, % of classical baseline (log)")
    ax.set_title("Relative throughput by ledger design (higher is better)", fontweight="bold")
    ax.axhline(100, color="#333", lw=0.8, ls="--")
    ax.legend(fontsize=8)
    ax.grid(axis="y", alpha=0.3, which="both")
    return _save(fig, out / "chart_relative_tps.png")


def plot_reuse_curve(curve: list[dict[str, str]], out: Path) -> Path:
    """Bytes per signature vs how many times one key signs (data-independent)."""
    policies = list(dict.fromkeys(r["policy"] for r in curve))
    schemes = [k for k in curve[0] if k not in ("policy", "uses")]
    titles = {"reveal": "Key revealed with every signature (UTXO / stateless account)",
              "register": "Key registered once, rotation allowed (key registry)"}
    fig, axes = plt.subplots(1, len(policies), figsize=(7.5 * len(policies), 6), sharey=True)
    axes = np.atleast_1d(axes)
    for ax, policy in zip(axes, policies):
        rows = [r for r in curve if r["policy"] == policy]
        k = np.array([float(r["uses"]) for r in rows])
        for name, color in zip(schemes, _colors(schemes)):
            y = np.array([float(r[name]) if r[name] else np.nan for r in rows])
            if " + " in name:  # dual-leaf construction
                color = "#D62728" if "Falcon" in name else "#FF7F0E"
                style = {"lw": 2.2, "ls": ":"}
            elif "SHRINCS" in name:
                style = {"lw": 2.6, "ls": "-"}
            else:
                style = {"lw": 1.4, "ls": "--" if "XMSS" in name or "LMS" in name else "-"}
            ax.plot(k, y, label=name, color=color, **style)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("Signatures made by one key (k)")
        ax.set_title(titles.get(policy, policy), fontsize=10, fontweight="bold")
        ax.grid(alpha=0.3, which="both")
    axes[0].set_ylabel("On-chain auth bytes per signature (log)")
    axes[-1].legend(fontsize=7, ncol=2, loc="upper right")
    fig.suptitle("Per-key reuse decides the cheapest PQ signature (dashed = stateful, ends at capacity; dotted = dual-leaf)",
                 fontsize=12, fontweight="bold")
    return _save(fig, out / "chart_reuse_curve.png")


def plot_all(benchmark_csv: Path, out_dir: Path, capacity_csv: Path | None = None,
             sweep_csv: Path | None = None, crossover_csv: Path | None = None,
             reuse_curve_csv: Path | None = None) -> list[Path]:
    bench = read_rows(benchmark_csv)
    paths = [plot_speed(bench, out_dir), plot_sizes(bench, out_dir)]
    if reuse_curve_csv and reuse_curve_csv.exists():
        paths.append(plot_reuse_curve(read_rows(reuse_curve_csv), out_dir))
    if capacity_csv and capacity_csv.exists():
        paths.append(plot_relative_tps(read_rows(capacity_csv), out_dir))
    if sweep_csv and sweep_csv.exists() and crossover_csv and crossover_csv.exists():
        paths.append(plot_crossover(read_rows(sweep_csv), read_rows(crossover_csv), out_dir))
    return paths
