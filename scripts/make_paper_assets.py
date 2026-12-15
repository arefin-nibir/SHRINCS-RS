"""Generate every figure, table and number used in paper/main.tex from the data.

    python scripts/make_paper_assets.py            # compute (cached) + render
    python scripts/make_paper_assets.py --force    # recompute the cached CSVs

Inputs: results/benchmark_results.csv, data/bigquery/*_reuse_{1m,3m,12m}.csv,
data/btc_window/*, data/eth_window/*, results/bigquery_pretest/strategies.csv.
Outputs: paper/data/*.csv (computed numbers), paper/figures/*.pdf,
paper/tables/*.tex, paper/numbers.tex (\\newcommand macros for in-text numbers).
Peak memory ~0.8 GB (the 2^24-leaf tree).
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from pqc_bench.model import REVEAL, load_histogram, load_profiles  # noqa: E402
from pqc_bench.model.reuse import from_scheme, key_cost  # noqa: E402
from pqc_bench.model.shrincs import (  # noqa: E402
    PUBLIC_KEY, STATELESS_SIGNATURE, _profile, bxmss, reuse_shaped, stateful_size, uxmss,
)

PAPER = ROOT / "paper"
DATA, FIG, TAB = PAPER / "data", PAPER / "figures", PAPER / "tables"
BQ = ROOT / "data" / "bigquery"

# ---- visual system: reference palette (validated categorical slots 1-5, fixed order),
# each scheme keeps its colour in every figure; line styles add a print/CVD-safe channel.
INK, INK2, MUTED, GRID, BASE, SURFACE = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7", "#ffffff"
STYLE = {
    "SHRINCS-RS (ours)": dict(color="#2a78d6", ls="-", lw=2.0),
    "SHRINCS-BXMSS": dict(color="#eb6834", ls="--", lw=2.0),
    "SHRINCS-UXMSS": dict(color="#1baf7a", ls="-.", lw=2.0),
    "Falcon-512": dict(color="#eda100", ls=":", lw=2.0),
    "SNOVA-24-5-4": dict(color="#e87ba4", ls=(0, (5, 1, 1, 1)), lw=2.0),
}
plt.rcParams.update({
    "font.family": "serif", "font.size": 8.5, "axes.titlesize": 9, "axes.labelsize": 8.5,
    "axes.edgecolor": BASE, "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": MUTED,
    "xtick.labelcolor": INK2, "ytick.labelcolor": INK2, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.5, "axes.spines.top": False, "axes.spines.right": False,
    "legend.frameon": False, "legend.fontsize": 7.5, "figure.dpi": 150, "savefig.bbox": "tight",
    "pdf.fonttype": 42, "axes.facecolor": SURFACE, "figure.facecolor": SURFACE,
})
COL1, COL2 = 3.45, 7.1  # single / double column width (inches)


# ------------------------------------------------------------------ helpers

def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def cached(name: str, force: bool, compute):
    path = DATA / f"{name}.csv"
    if force or not path.exists():
        print(f"  computing {name} ...", flush=True)
        write_csv(path, compute())
    return read_csv(path)


def bps(profile, h) -> float:
    return sum(n * key_cost(profile, u, REVEAL) for u, n in zip(h.uses, h.keys)) / h.signatures


def hist(chain: str, window: str):
    return load_histogram(BQ / f"{chain}_reuse_{window}.csv")


def fmt(x: float, nd: int = 0) -> str:
    return f"{x:,.{nd}f}".replace(",", "{,}")


def pct(x: float, nd: int = 1) -> str:
    return f"{x * 100:+.{nd}f}\\%".replace("-", "$-$").replace("+", "$+$")


def write_tex(name: str, body: str) -> None:
    TAB.mkdir(parents=True, exist_ok=True)
    (TAB / f"{name}.tex").write_text(body, encoding="utf-8")


# ------------------------------------------------------------------ computations

CHAINS = ("btc", "eth")
WINDOWS = ("1m", "3m", "12m")
# Training window: the 30 days just before the 12-month test window (2025-10-07..2025-11-06), so training
# and test data are disjoint. pre1/pre2 are the two months before that (spread across training months).
TRAIN = "pre0"
PRE = ("pre0", "pre1", "pre2")
WLABEL = {"pre0": "1 mo before test (Oct 2025)", "pre1": "2nd mo before test (Sep 2025)",
          "pre2": "3rd mo before test (Aug 2025)", "1m": "last 1 mo of test\u2020", "3m": "last 3 mo of test\u2020",
          "12m": "12 mo (in-sample)", "1d": "1 d crawl", "6h": "6 h crawl"}
LABEL = {"btc": "Bitcoin", "eth": "Ethereum"}


def compute_datasets():
    rows = []
    for c in CHAINS:
        for w in (TRAIN, *WINDOWS):
            h = hist(c, w)
            rows.append({
                "chain": c, "window": w, "signatures": round(h.signatures), "keys": round(h.total_keys),
                "single_use_key_share": h.keys[0] / h.total_keys if h.uses[0] == 1 else 0.0,
                "sig_share_over_1023": h.share_of_signatures_above(1023),
                "sig_share_over_2p16": h.share_of_signatures_above(2 ** 16),
                "sig_share_over_2p20": h.share_of_signatures_above(2 ** 20),
                "max_uses": max(h.uses),
            })
    return rows


def compute_survival():
    """Share of signatures (and of keys) from keys used >= q times, 12 months."""
    rows = []
    for c in CHAINS:
        h = hist(c, "12m")
        pairs = sorted(zip(h.uses, h.keys))
        sigs, keys = h.signatures, h.total_keys
        acc_s = acc_k = 0.0
        tail = []
        for u, n in reversed(pairs):
            acc_s += u * n
            acc_k += n
            tail.append((u, acc_s / sigs, acc_k / keys))
        for u, s, k in reversed(tail):
            rows.append({"chain": c, "uses": u, "sig_share_ge": s, "key_share_ge": k})
    return rows


def compute_budget():
    rows = []
    for c in CHAINS:
        train, test = hist(c, TRAIN), hist(c, "12m")
        for e in range(16, 25):
            rows.append({"chain": c, "leaves_log2": e,
                         "bxmss": bps(_profile("b", bxmss(e)), test),
                         "rs": bps(_profile("r", reuse_shaped(train, 2 ** e)), test)})
            print(f"    {c} 2^{e} done", flush=True)
    return rows


def compute_transfer():
    tests = {c: hist(c, "12m") for c in CHAINS}
    rows = [{"train": "none (BXMSS-23)", **{f"test_{c}": bps(_profile("b", bxmss(23)), tests[c]) for c in CHAINS}}]
    for c in CHAINS:
        for w in ("1d" if c == "btc" else "6h", *PRE, "1m", "3m", "12m"):
            if w in ("1d", "6h"):
                path = ROOT / ("data/btc_window/144blk/btc_reuse.csv" if c == "btc" else "data/eth_window/1800blk/eth_reuse.csv")
                h = load_histogram(path)
            else:
                h = hist(c, w)
            rs = _profile("r", reuse_shaped(h, 2 ** 23))
            rows.append({"train": f"{c}-{w}", **{f"test_{t}": bps(rs, tests[t]) for t in CHAINS}})
            print(f"    trained {c}-{w}", flush=True)
    return rows


def compute_baselines():
    prof = {p.name: p for p in load_profiles(ROOT / "results/benchmark_results.csv")}
    rows = []
    for c in CHAINS:
        h = hist(c, "12m")
        row = {"chain": c}
        for name in ("Falcon-512", "SNOVA-24-5-4", "ML-DSA-44", "MAYO-1", "SPHINCS+-SHA2-128s"):
            row[name] = bps(from_scheme(prof[name]), h)
        row["SHRINCS-UXMSS"] = bps(_profile("u", uxmss()), h)
        row["SHRINCS-BXMSS-20"] = bps(_profile("b", bxmss(20)), h)
        row["SHRINCS-BXMSS-23"] = bps(_profile("b", bxmss(23)), h)
        rows.append(row)
    return rows


def compute_shapes():
    """Per-signature on-chain bytes (sig + revealed 48 B key) of the q-th signature."""
    rs = reuse_shaped(hist("btc", TRAIN), 2 ** 23)
    shapes = {"SHRINCS-RS (ours)": rs, "SHRINCS-BXMSS": bxmss(23), "SHRINCS-UXMSS": uxmss()}
    qs = sorted({round(10 ** (i / 40)) for i in range(0, 40 * 7 + 1)})
    return [{"q": q, **{k: s.marginal(q) + PUBLIC_KEY for k, s in shapes.items()}} for q in qs]


def compute_windows():
    """Bytes/signature vs window length (Bitcoin): block-crawl windows then BigQuery."""
    rs = _profile("r", reuse_shaped(hist("btc", TRAIN), 2 ** 23))
    srcs = [("1 d", ROOT / "data/btc_window/144blk/btc_reuse.csv", "crawl"),
            ("3 d", ROOT / "data/btc_window/432blk/btc_reuse.csv", "crawl"),
            ("7 d", ROOT / "data/btc_window/1008blk/btc_reuse.csv", "crawl"),
            ("1 m", BQ / "btc_reuse_1m.csv", "bigquery"), ("3 m", BQ / "btc_reuse_3m.csv", "bigquery"),
            ("12 m", BQ / "btc_reuse_12m.csv", "bigquery")]
    rows = []
    for label, path, src in srcs:
        h = load_histogram(path)
        rows.append({"window": label, "source": src, "uxmss": bps(_profile("u", uxmss()), h),
                     "bxmss23": bps(_profile("b", bxmss(23)), h), "rs": bps(rs, h),
                     "sig_share_over_1023": h.share_of_signatures_above(1023)})
    return rows


# ------------------------------------------------------------------ figures

def _save(fig, name: str) -> None:
    fig.savefig(FIG / f"{name}.pdf")
    fig.savefig(FIG / f"{name}.png", dpi=200)  # preview / slides

def fig_survival(rows):
    fig, axes = plt.subplots(1, 2, figsize=(COL2, 2.35), sharey=True)
    for ax, c in zip(axes, CHAINS):
        r = [x for x in rows if x["chain"] == c]
        u = [float(x["uses"]) for x in r]
        ax.step(u, [float(x["sig_share_ge"]) for x in r], where="post", color=INK, lw=1.8, label="share of signatures")
        ax.step(u, [float(x["key_share_ge"]) for x in r], where="post", color=MUTED, lw=1.4, ls="--", label="share of keys")
        for q, txt in ((2 ** 16, "$2^{16}$"), (2 ** 20, "$2^{20}$")):
            ax.axvline(q, color=BASE, lw=0.8)
            ax.text(q * 1.15, 0.93, txt, color=MUTED, fontsize=7)
        ax.set_xscale("log")
        ax.set_xlim(1, 1e7)
        ax.set_ylim(0, 1.0)
        ax.set_title(f"{LABEL[c]}, 12 months", loc="left", color=INK)
        ax.set_xlabel("uses per key, $q$")
    axes[0].set_ylabel("share from keys used $\\geq q$ times")
    axes[0].legend(loc="upper right", bbox_to_anchor=(1.0, 0.86))
    _save(fig, "survival")
    plt.close(fig)


def fig_shapes(rows):
    fig, ax = plt.subplots(figsize=(COL1, 2.5))
    q = [float(r["q"]) for r in rows]
    for name in ("SHRINCS-UXMSS", "SHRINCS-BXMSS", "SHRINCS-RS (ours)"):
        st = STYLE[name]
        label = {"SHRINCS-BXMSS": "SHRINCS-BXMSS-23", "SHRINCS-RS (ours)": "SHRINCS-RS-$2^{23}$ (ours)"}.get(name, name)
        ax.step(q, [float(r[name]) for r in rows], where="post", label=label, **st)
    for name, val in (("Falcon-512", 655 + 897), ("SNOVA-24-5-4", 248 + 1016)):
        ax.axhline(val, **{k: v for k, v in STYLE[name].items() if k != "lw"}, lw=1.2)
        ax.text(2e3, val + (70 if name == "Falcon-512" else 40), name, color=INK2, fontsize=7)
    ax.set_xscale("log")
    ax.set_xlim(1, 1.2e7)
    ax.set_ylim(0, 6200)
    ax.set_xlabel("$q$-th signature of a key")
    ax.set_ylabel("bytes on chain (signature + key)")
    ax.legend(loc="center right", bbox_to_anchor=(0.97, 0.52), fontsize=6.8, handlelength=2.2)
    _save(fig, "shapes")
    plt.close(fig)


def fig_budget(rows, baselines):
    fig, axes = plt.subplots(1, 2, figsize=(COL2, 2.4), sharey=True)
    for ax, c in zip(axes, CHAINS):
        r = [x for x in rows if x["chain"] == c]
        e = [int(x["leaves_log2"]) for x in r]
        ax.plot(e, [float(x["bxmss"]) for x in r], marker="s", ms=4, label="SHRINCS-BXMSS", **STYLE["SHRINCS-BXMSS"])
        ax.plot(e, [float(x["rs"]) for x in r], marker="o", ms=4, label="SHRINCS-RS (ours)",
                **STYLE["SHRINCS-RS (ours)"])
        b = next(x for x in baselines if x["chain"] == c)
        for name in ("Falcon-512", "SNOVA-24-5-4"):
            ax.axhline(float(b[name]), **{k: v for k, v in STYLE[name].items() if k != "lw"}, lw=1.2)
            dy = 45 if name == "Falcon-512" else -140
            ax.text(24.2, float(b[name]) + dy, name, color=INK2, fontsize=7, ha="right")
        best = min(r, key=lambda x: float(x["rs"]))
        ax.annotate(f"{float(best['rs']):,.0f} B", (int(best["leaves_log2"]), float(best["rs"])),
                    xytext=(0, -14), textcoords="offset points", ha="center", color=INK, fontsize=7)
        ax.set_xticks(e)
        ax.set_xticklabels([f"$2^{{{x}}}$" for x in e])
        ax.set_title(f"{LABEL[c]}: tested on 12 months", loc="left", color=INK)
        ax.set_xlabel("leaf budget (key-generation cost)")
        ax.set_ylim(0, 3000)
    axes[0].set_ylabel("bytes per signature")
    axes[0].legend(loc="upper right")
    _save(fig, "budget")
    plt.close(fig)


def fig_windows(rows):
    fig, ax = plt.subplots(figsize=(COL1, 2.4))
    x = list(range(len(rows)))
    for key, name in (("uxmss", "SHRINCS-UXMSS"), ("bxmss23", "SHRINCS-BXMSS"), ("rs", "SHRINCS-RS (ours)")):
        label = {"SHRINCS-BXMSS": "SHRINCS-BXMSS-23", "SHRINCS-RS (ours)": "SHRINCS-RS-$2^{23}$ (ours)"}.get(name, name)
        ax.plot(x, [float(r[key]) for r in rows], marker="o", ms=4, label=label, **STYLE[name])
    ax.axhline(1552, **{k: v for k, v in STYLE["Falcon-512"].items() if k != "lw"}, lw=1.2)
    ax.text(5, 1552 + 70, "Falcon-512", color=INK2, fontsize=7, ha="right")
    ax.axvline(2.5, color=BASE, lw=0.8)
    ax.text(1.0, 200, "block crawl", ha="center", color=MUTED, fontsize=7)
    ax.text(4.0, 200, "BigQuery (P2WPKH)", ha="center", color=MUTED, fontsize=7)
    ax.set_xticks(x)
    ax.set_xticklabels([r["window"] for r in rows])
    ax.set_ylim(0, 4700)
    ax.set_xlabel("observation window (Bitcoin)")
    ax.set_ylabel("bytes per signature")
    ax.legend(loc="upper left", ncol=1)
    _save(fig, "windows")
    plt.close(fig)


def fig_benchmark(bench):
    order = ["ECDSA-secp256k1", "ML-DSA-44", "Falcon-512", "SPHINCS+-SHA2-128f", "SPHINCS+-SHA2-128s",
             "MAYO-1", "SNOVA-24-5-4", "UOV-Ip-pkc", "XMSS-SHA2_10_192"]
    b = {r["algorithm"]: r for r in bench}
    order = [o for o in order if o in b][::-1]
    fig, axes = plt.subplots(1, 3, figsize=(COL2, 2.6), sharey=True)
    for ax, (col, title) in zip(axes, (("keygen_median_us", "key generation"), ("sign_median_us", "sign"),
                                       ("verify_median_us", "verify"))):
        vals = [float(b[o][col]) for o in order]
        ax.barh(range(len(order)), vals, height=0.62, color="#2a78d6", edgecolor=SURFACE, linewidth=1.0)
        ax.set_xscale("log")
        ax.set_title(f"{title} (median, $\\mu$s)", loc="left", color=INK)
        for i, v in enumerate(vals):
            ax.text(v * 1.25, i, f"{v:,.0f}" if v >= 10 else f"{v:.1f}", va="center", fontsize=6.5, color=INK2)
        ax.set_xlim(right=max(vals) * 30)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(range(len(order)))
    axes[0].set_yticklabels(order)
    _save(fig, "benchmark")
    plt.close(fig)


# ------------------------------------------------------------------ tables + macros

def tables(datasets, budget, transfer, baselines, windows, bench, strategies):
    # T: schemes (measured + spec)
    keep = ["ECDSA-secp256k1", "ML-DSA-44", "Falcon-512", "SPHINCS+-SHA2-128f", "SPHINCS+-SHA2-128s",
            "MAYO-1", "SNOVA-24-5-4", "UOV-Ip-pkc", "XMSS-SHA2_10_192"]
    b = {r["algorithm"]: r for r in bench}
    lines = []
    for a in keep:
        r = b[a]
        lvl = r["nist_level"] or "--"
        lines.append(f"{a.replace('_', '{\\_}')} & {lvl} & {fmt(float(r['public_key_size']))} & {fmt(float(r['signature_size_mean']))} & "
                     f"{fmt(float(r['public_key_size']) + float(r['signature_size_mean']))} & "
                     f"{fmt(float(r['sign_median_us']), 1)} & {fmt(float(r['verify_median_us']), 1)} \\\\")
    lines.append("\\midrule")
    lines.append(f"SHRINCS stateful, depth $d$ & 1 & 48 & {stateful_size(1)}--{format(stateful_size(255), ",").replace(",", "{,}")} & "
                 f"$579+16d+\\lceil d/8\\rceil$ & -- & -- \\\\")
    lines.append(f"SHRINCS stateless fallback & 1 & 48 & {fmt(STATELESS_SIGNATURE)} & {fmt(STATELESS_SIGNATURE + 48)} & -- & -- \\\\")
    write_tex("schemes", "\n".join(lines) + "\n")

    # T: datasets
    lines = []
    for r in datasets:
        win = "1 mo (train)" if r["window"] == TRAIN else r["window"].replace("m", " mo")
        lines.append(f"{LABEL[r['chain']]} & {win} & {fmt(float(r['signatures']) / 1e6, 1)} & "
                     f"{fmt(float(r['keys']) / 1e6, 1)} & {float(r['single_use_key_share']) * 100:.1f}\\% & "
                     f"{float(r['sig_share_over_1023']) * 100:.1f}\\% & {float(r['sig_share_over_2p20']) * 100:.1f}\\% & "
                     f"{fmt(float(r['max_uses']) / 1e6, 2)} \\\\")
    write_tex("datasets", "\n".join(lines) + "\n")

    # T: headline (12 m, 2^23)
    base = {r["chain"]: r for r in baselines}
    strat = {(r["window"], r["p_loss"], r["strategy"]): r for r in strategies}
    head_rows = [("Falcon-512 (FIPS 206 draft)", "Falcon-512"), ("ML-DSA-44 (FIPS 204)", "ML-DSA-44"),
                 ("SNOVA-24-5-4 (on-ramp)", "SNOVA-24-5-4"), ("SHRINCS-UXMSS (draft default)", "SHRINCS-UXMSS"),
                 ("SHRINCS-BXMSS-20", "SHRINCS-BXMSS-20"), ("SHRINCS-BXMSS-23", "SHRINCS-BXMSS-23")]
    lines = [f"{lab} & {fmt(float(base['btc'][k]))} & {fmt(float(base['eth'][k]))} \\\\" for lab, k in head_rows]
    rs = {c: float(strat[(f"{c}-12m", "0.0", "single")]["bytes_per_signature"]) for c in CHAINS}
    orc = {c: float(strat[(f"{c}-12m", "0.0", "oracle")]["bytes_per_signature"]) for c in CHAINS}
    lines.append("\\midrule")
    lines.append("\\textbf{SHRINCS-RS-$2^{23}$ (ours, trained on month before test)} & "
                 + " & ".join(f"\\textbf{{{fmt(rs[c])}}}" for c in CHAINS) + " \\\\")
    lines.append("\\quad vs.\\ Falcon-512 / vs.\\ BXMSS-23 & "
                 + " & ".join(f"{pct(rs[c] / float(base[c]['Falcon-512']) - 1)} / {pct(rs[c] / float(base[c]['SHRINCS-BXMSS-23']) - 1)}"
                              for c in CHAINS) + " \\\\")
    lines.append("Per-key oracle over all schemes (lower bound on cost) & " + " & ".join(fmt(orc[c]) for c in CHAINS) + " \\\\")
    write_tex("headline", "\n".join(lines) + "\n")

    # T: state loss
    lines = []
    for p in ("0.0", "0.05"):
        for s, lab in (("single", "SHRINCS-RS alone"), ("dual-leaf", "Dual-leaf SHRINCS-RS $+$ stateless leaf"),
                       ("oracle", "Per-key oracle (no dual-leaf)")):
            vals = [float(strat[(f"{c}-12m", p, s)]["bytes_per_signature"]) for c in CHAINS]
            sec = [strat[(f"{c}-12m", p, s)]["schemes"].split(" + ")[-1] if s == "dual-leaf" else "" for c in CHAINS]
            extra = f" ({sec[0]})" if s == "dual-leaf" and p != "0.0" else ""
            lines.append(f"{float(p) * 100:.0f}\\% & {lab}{extra} & {fmt(vals[0])} & {fmt(vals[1])} \\\\")
        if p == "0.0":
            lines.append("\\midrule")
    write_tex("stateloss", "\n".join(lines) + "\n")

    # T: transfer (2^23, tested on 12 m)
    t0 = transfer[0]
    lines = []
    for r in transfer[1:]:
        c, w = r["train"].split("-")
        vals = []
        for t in CHAINS:
            v, ref = float(r[f"test_{t}"]), float(t0[f"test_{t}"])
            cell = f"{fmt(v)} ({pct(v / ref - 1)})"
            vals.append(f"\\emph{{{cell}}}" if (w == "12m" and t == c) else cell)
        lines.append(f"{LABEL[c]}, {WLABEL[w]} & " + " & ".join(vals) + " \\\\")
    lines.insert(0, "none: SHRINCS-BXMSS-23 & " + " & ".join(fmt(float(t0[f"test_{t}"])) for t in CHAINS) + " \\\\\n\\midrule")
    write_tex("transfer", "\n".join(lines) + "\n")

    # T: budget (compact)
    lines = []
    for e in (16, 18, 20, 21, 22, 23, 24):
        cells = []
        for c in CHAINS:
            r = next(x for x in budget if x["chain"] == c and int(x["leaves_log2"]) == e)
            bx, rv = float(r["bxmss"]), float(r["rs"])
            cells.append(f"{fmt(bx)} & {fmt(rv)} & {pct(rv / bx - 1)}")
        lines.append(f"$2^{{{e}}}$ & " + " & ".join(cells) + " \\\\")
    write_tex("budget", "\n".join(lines) + "\n")

    # macros for in-text numbers
    d = {(r["chain"], r["window"]): r for r in datasets}
    best = {c: min((x for x in budget if x["chain"] == c), key=lambda x: float(x["rs"])) for c in CHAINS}
    m = {
        "btcSigsTwelve": fmt(float(d[("btc", "12m")]["signatures"]) / 1e6, 1),
        "ethSigsTwelve": fmt(float(d[("eth", "12m")]["signatures"]) / 1e6, 1),
        "btcKeysTwelve": fmt(float(d[("btc", "12m")]["keys"]) / 1e6, 1),
        "ethKeysTwelve": fmt(float(d[("eth", "12m")]["keys"]) / 1e6, 1),
        "btcRS": fmt(rs["btc"]), "ethRS": fmt(rs["eth"]),
        "btcVsFalcon": pct(rs["btc"] / float(base["btc"]["Falcon-512"]) - 1, 1),
        "ethVsFalcon": pct(rs["eth"] / float(base["eth"]["Falcon-512"]) - 1, 1),
        "btcVsBX": pct(rs["btc"] / float(base["btc"]["SHRINCS-BXMSS-23"]) - 1, 1),
        "ethVsBX": pct(rs["eth"] / float(base["eth"]["SHRINCS-BXMSS-23"]) - 1, 1),
        "btcOracleGap": f"{(rs['btc'] / orc['btc'] - 1) * 100:.1f}\\%",
        "ethOracleGap": f"{(rs['eth'] / orc['eth'] - 1) * 100:.1f}\\%",
        "btcUX": fmt(float(base["btc"]["SHRINCS-UXMSS"])), "ethUX": fmt(float(base["eth"]["SHRINCS-UXMSS"])),
        "btcBestBudget": f"2^{{{best['btc']['leaves_log2']}}}", "ethBestBudget": f"2^{{{best['eth']['leaves_log2']}}}",
    }
    for c in CHAINS:
        # spread across the three disjoint training months, and the cross-chain penalty, vs. in-sample
        own = next(float(r[f"test_{c}"]) for r in transfer if r["train"] == f"{c}-12m")
        pre = [float(r[f"test_{c}"]) for r in transfer if r["train"] in {f"{c}-{w}" for w in PRE}]
        other = "eth" if c == "btc" else "btc"
        xs = [float(r[f"test_{c}"]) for r in transfer if r["train"] in {f"{other}-{w}" for w in PRE}]
        m[f"{c}PreLo"], m[f"{c}PreHi"] = fmt(min(pre)), fmt(max(pre))
        m[f"{c}PreGap"] = f"{(max(pre) / own - 1) * 100:.1f}"
        m[f"{c}CrossGap"] = f"{(max(xs) / own - 1) * 100:.1f}"
        lost = float(strat[(f"{c}-12m", "0.05", "single")]["bytes_per_signature"])
        dual = float(strat[(f"{c}-12m", "0.05", "dual-leaf")]["bytes_per_signature"])
        m[f"{c}DualLoss"] = pct(dual / lost - 1, 1)
    (PAPER / "numbers.tex").write_text(
        "% generated by scripts/make_paper_assets.py -- do not edit\n"
        + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in m.items()), encoding="utf-8")


# ------------------------------------------------------------------ main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    for d in (DATA, FIG, TAB):
        d.mkdir(parents=True, exist_ok=True)

    datasets = cached("datasets", args.force, compute_datasets)
    survival = cached("survival", args.force, compute_survival)
    shapes = cached("shapes", args.force, compute_shapes)
    baselines = cached("baselines", args.force, compute_baselines)
    windows = cached("windows", args.force, compute_windows)
    transfer = cached("transfer", args.force, compute_transfer)
    budget = cached("budget", args.force, compute_budget)
    bench = read_csv(ROOT / "results/benchmark_results.csv")
    strategies = read_csv(ROOT / "results/bigquery_pretest/strategies.csv")
    strategies = [r for r in strategies if r["portfolio"] == "all" and r["policy"] == REVEAL]
    for r in strategies:
        r["p_loss"] = str(float(r["p_loss"]))

    fig_survival(survival)
    fig_shapes(shapes)
    fig_budget(budget, baselines)
    fig_windows(windows)
    fig_benchmark(bench)
    tables(datasets, budget, transfer, baselines, windows, bench, strategies)
    print(f"figures -> {FIG}\ntables  -> {TAB}\nnumbers -> {PAPER / 'numbers.tex'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
