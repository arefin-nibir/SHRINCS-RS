"""Extension analyses for the paper (run after make_paper_assets.py).

    python scripts/make_paper_extensions.py            # compute (cached) + render
    python scripts/make_paper_extensions.py --force    # recompute the cached CSVs

1. entropy   -- reuse-entropy lower bound and the exact excess-depth identity
                E_p[d] = H(p) + D(p || 2^-d)   (full tree, Kraft equality)
2. rotation  -- what if heavy (> 1,023 uses) keys rotate addresses on a UTXO ledger?
3. blockspace -- annual block space, Bitcoin vbytes/fees, Ethereum calldata gas
4. privacy   -- bits about a key's activity leaked by a signature's leaf depth

Outputs: paper/data/{entropy,entropy_budget,rotation,blockspace,privacy}.csv,
paper/figures/{entropy_budget,rotation}.{pdf,png}, paper/tables/{entropy,rotation,
blockspace,privacy}.tex and paper/numbers_ext.tex. Peak memory ~1.5 GB (2^24 weights).
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_paper_assets as A  # noqa: E402  (shares paths, style and helpers)

from pqc_bench.model.reuse import ReuseHistogram  # noqa: E402
from pqc_bench.model.shrincs import (  # noqa: E402
    STATELESS_SIGNATURE, LeafSchedule, _profile, bxmss, reuse_shaped, survival_weights, uxmss,
)

plt = A.plt
CHAINS, LABEL, fmt, pct = A.CHAINS, A.LABEL, A.fmt, A.pct
L23 = 2 ** 23
C0 = 531  # s(d) = 531 + 16 d + ceil(d/8)  (eq. 1, d <= 64)
HEAVY = 1023  # "service" keys: more than 1,023 uses in 12 months
DAYS = 360  # length of the "12 m" window


# ------------------------------------------------------------------ helpers

def weights(h: ReuseHistogram, leaves: int) -> np.ndarray:
    return np.asarray(survival_weights(h, leaves), dtype=np.float64)


def depth_array(s: LeafSchedule) -> np.ndarray:
    return np.repeat(np.array([d for d, _ in s.runs], dtype=np.float64), [c for _, c in s.runs])


def entropy_bits(p: np.ndarray) -> float:
    p = p[p > 0]
    return float(-(p * np.log2(p)).sum())


def kl_bits(p: np.ndarray, d: np.ndarray) -> float:
    """D(p || r) with r_q = 2^-d_q."""
    m = p > 0
    return float((p[m] * (np.log2(p[m]) + d[m])).sum())


def bound_bps(h: ReuseHistogram, w: np.ndarray, leaves: int) -> float:
    """Lower bound on bytes/signature for ANY full tree with ``leaves`` leaves (reveal policy)."""
    W = w.sum()
    H = entropy_bits(w / W)
    stateful = W * (C0 + (16 + 1 / 8) * H)  # ceil(d/8) >= d/8, E[d] >= H
    fallback = sum(n * max(0.0, u - leaves) for u, n in zip(h.uses, h.keys)) * STATELESS_SIGNATURE
    return (stateful + fallback) / h.signatures + 48


def rotate(h: ReuseHistogram, adoption: float, period: int) -> ReuseHistogram:
    """A share ``adoption`` of heavy keys moves to a fresh address every ``period`` uses."""
    acc: dict[float, float] = {}
    for u, n in zip(h.uses, h.keys):
        if u <= HEAVY or adoption == 0:
            acc[u] = acc.get(u, 0.0) + n
            continue
        acc[u] = acc.get(u, 0.0) + (1 - adoption) * n
        full, rest = divmod(u, period)
        acc[float(period)] = acc.get(float(period), 0.0) + adoption * n * full
        if rest > 1e-9:
            r = max(1.0, rest)
            acc[r] = acc.get(r, 0.0) + adoption * n * rest / r  # keep the signature count exact
    items = sorted((u, n) for u, n in acc.items() if n > 0)
    return ReuseHistogram(f"{h.name}-rot{period}-{adoption}", h.source, tuple(u for u, _ in items),
                          tuple(n for _, n in items))


def ordinal_counts(s: LeafSchedule, u: float) -> list[float]:
    """How many of a u-use key's signatures fall in each depth run (+ stateless fallback)."""
    out, start = [], 0
    for _, c in s.runs:
        out.append(min(max(u - start, 0.0), c))
        start += c
    out.append(max(u - start, 0.0))
    return out


# ------------------------------------------------------------------ 1. entropy

def compute_entropy():
    rows = []
    for c in CHAINS:
        test_h = A.hist(c, "12m")
        w = weights(test_h, L23)
        p = w / w.sum()
        H = entropy_bits(p)
        lb = bound_bps(test_h, w, L23)
        for label, schedule in [("BXMSS-23", bxmss(23))] + [
                (f"RS {t}", reuse_shaped(A.hist(t.split('-')[0], t.split('-')[1]), L23))
                for t in (f"{c}-12m", f"{c}-{A.TRAIN}", f"{'eth' if c == 'btc' else 'btc'}-{A.TRAIN}")]:
            d = depth_array(schedule)
            ed = float((p * d).sum())
            rows.append({"chain": c, "tree": label, "H": H, "Ed": ed, "kl": kl_bits(p, d),
                         "bps": A.bps(_profile("x", schedule), test_h), "bound_bps": lb})
            print(f"    {c} {label}: H={H:.3f} E[d]={ed:.3f}", flush=True)
        del w, p
    return rows


def compute_entropy_budget():
    rows = []
    for c in CHAINS:
        test_h, train_h = A.hist(c, "12m"), A.hist(c, A.TRAIN)
        w_all = weights(test_h, 2 ** 24)
        for e in range(16, 25):
            w = w_all[: 2 ** e]
            p = w / w.sum()
            d = depth_array(reuse_shaped(train_h, 2 ** e))
            rows.append({"chain": c, "leaves_log2": e, "H": entropy_bits(p), "Ed_rs": float((p * d).sum()),
                         "Ed_bx": float(e), "bound_bps": bound_bps(test_h, w, 2 ** e)})
            print(f"    {c} 2^{e}", flush=True)
        del w_all
    return rows


# ------------------------------------------------------------------ 2. rotation

ADOPT = (0.0, 0.25, 0.5, 0.75, 1.0)
PERIODS = (256, 1)


def compute_rotation():
    rows = []
    for c in CHAINS:
        test0, train0 = A.hist(c, "12m"), A.hist(c, A.TRAIN)
        rs_fixed = _profile("r", reuse_shaped(train0, L23))
        for period in PERIODS:
            for a in ADOPT:
                test, train = rotate(test0, a, period), rotate(train0, a, period)
                rows.append({
                    "chain": c, "period": period, "adoption": a,
                    "uxmss": A.bps(_profile("u", uxmss()), test),
                    "bxmss23": A.bps(_profile("b", bxmss(23)), test),
                    "rs_fixed": A.bps(rs_fixed, test),
                    "rs_refit": A.bps(_profile("r", reuse_shaped(train, L23)), test) if a else A.bps(rs_fixed, test),
                    "falcon": 1552.21})
                print(f"    {c} R={period} a={a}", flush=True)
    return rows


# ------------------------------------------------------------------ 3. block space

FEERATES = (2, 10)  # sat/vB, stated assumptions
GAS_PER_BYTE = 16  # EIP-2028 non-zero calldata byte


def compute_blockspace(baselines, strategies):
    base = {r["chain"]: r for r in baselines}
    rs = {c: float(next(r for r in strategies if r["window"] == f"{c}-12m" and r["p_loss"] == "0.0"
                        and r["strategy"] == "single")["bytes_per_signature"]) for c in CHAINS}
    ds = {r["chain"]: r for r in A.read_csv(A.DATA / "datasets.csv") if r["window"] == "12m"}
    rows = []
    for c in CHAINS:
        sigs = float(ds[c]["signatures"]) * 365 / DAYS
        for name, key in (("Falcon-512", "Falcon-512"), ("ML-DSA-44", "ML-DSA-44"), ("SNOVA-24-5-4", "SNOVA-24-5-4"),
                          ("SHRINCS-UXMSS", "SHRINCS-UXMSS"), ("SHRINCS-BXMSS-23", "SHRINCS-BXMSS-23"),
                          ("SHRINCS-RS-2^23", None)):
            b = rs[c] if key is None else float(base[c][key])
            rows.append({"chain": c, "scheme": name, "bps": b, "sigs_per_year": sigs, "gb_per_year": b * sigs / 1e9,
                         "vbytes": b / 4, **{f"btc_per_year_{r}": b / 4 * r * sigs / 1e8 for r in FEERATES},
                         "gas": b * GAS_PER_BYTE})
    return rows


# ------------------------------------------------------------------ 4. privacy

def compute_privacy():
    rows = []
    for c in CHAINS:
        h = A.hist(c, "12m")
        S = h.signatures
        shapes = [("SHRINCS-UXMSS", uxmss()), ("SHRINCS-BXMSS-20", bxmss(20)), ("SHRINCS-BXMSS-23", bxmss(23)),
                  ("SHRINCS-RS-2^23", reuse_shaped(A.hist(c, A.TRAIN), L23))]
        pk = np.array([u * n / S for u, n in zip(h.uses, h.keys)])
        HK = entropy_bits(pk / pk.sum())
        for name, s in shapes:
            tot = np.zeros(len(s.runs) + 1)
            cond = 0.0
            for u, n in zip(h.uses, h.keys):
                cnt = np.array(ordinal_counts(s, u))
                tot += n * cnt
                cond += n * u / S * entropy_bits(cnt / cnt.sum())
            HD = entropy_bits(tot / tot.sum())
            rows.append({"chain": c, "shape": name, "H_depth": HD, "I_K_D": HD - cond, "H_K": HK,
                         "distinct_depths": len(s.runs)})
            print(f"    {c} {name}: H(D)={HD:.2f} I(K;D)={HD - cond:.2f} of H(K)={HK:.2f}", flush=True)
    return rows


# ------------------------------------------------------------------ figures

def fig_entropy_budget(rows):
    fig, axes = plt.subplots(1, 2, figsize=(A.COL2, 2.4), sharey=True)
    for ax, c in zip(axes, CHAINS):
        r = [x for x in rows if x["chain"] == c]
        e = [int(x["leaves_log2"]) for x in r]
        ax.plot(e, [float(x["Ed_bx"]) for x in r], marker="s", ms=3, label="SHRINCS-BXMSS ($\\log_2 L$)",
                **A.STYLE["SHRINCS-BXMSS"])
        ax.plot(e, [float(x["Ed_rs"]) for x in r], marker="o", ms=3, label="SHRINCS-RS (trained on month before test)",
                **A.STYLE["SHRINCS-RS (ours)"])
        ax.plot(e, [float(x["H"]) for x in r], color=A.INK, lw=1.2, ls=(0, (2, 2)),
                label="entropy bound $H(p)$, any shape")
        ax.set_title(f"{LABEL[c]}, tested on 12 months", loc="left", color=A.INK)
        ax.set_xlabel("leaf budget $\\log_2 L$")
        ax.set_xticks(e)
    axes[0].set_ylabel("mean leaf depth per signature")
    axes[0].set_ylim(6, 28)
    axes[0].legend(loc="upper left")
    A._save(fig, "entropy_budget")
    plt.close(fig)


def fig_rotation(rows):
    fig, axes = plt.subplots(1, 2, figsize=(A.COL2, 2.5), sharey=True)
    for ax, c in zip(axes, CHAINS):
        for period, ls_alpha in ((256, 1.0), (1, 0.45)):
            r = [x for x in rows if x["chain"] == c and int(x["period"]) == period]
            a = [float(x["adoption"]) * 100 for x in r]
            suffix = f", R={period}"
            for key, style, lab in (("uxmss", "SHRINCS-UXMSS", "UXMSS"),
                                    ("bxmss23", "SHRINCS-BXMSS", "BXMSS-23"),
                                    ("rs_refit", "SHRINCS-RS (ours)", "SHRINCS-RS refit")):
                ax.plot(a, [float(x[key]) for x in r], marker="o", ms=2.5, alpha=ls_alpha,
                        label=lab + suffix, **A.STYLE[style])
        ax.axhline(1552.21, color=A.STYLE["Falcon-512"]["color"], ls=":", lw=1.2)
        ax.text(2, 1600, "Falcon-512", color=A.INK2, fontsize=7)
        ax.set_title(LABEL[c], loc="left", color=A.INK)
        ax.set_xlabel("heavy keys that rotate (%)")
        ax.set_ylim(0, 3600)
    axes[0].set_ylabel("bytes per signature, 12 months")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=3, fontsize=7, bbox_to_anchor=(0.5, -0.24))
    A._save(fig, "rotation")
    plt.close(fig)


# ------------------------------------------------------------------ tables + macros

def tables(ent, entb, rot, bs, prv):
    lines = []
    for c in CHAINS:
        r = [x for x in ent if x["chain"] == c]
        H, lb = float(r[0]["H"]), float(r[0]["bound_bps"])
        first = True
        for x in r:
            tree = x["tree"].replace("RS ", "SHRINCS-RS, trained on ").replace("btc-", "Bitcoin ").replace(
                "eth-", "Ethereum ").replace("12m", "12 mo (in-sample)").replace(A.TRAIN, "month before test")
            lines.append(f"{LABEL[c] if first else ''} & {tree} & {float(x['Ed']):.2f} & {float(x['kl']):.2f} & "
                         f"{fmt(float(x['bps']))} & {fmt(float(x['bps']) - lb)} \\\\")
            first = False
        lines.append(f" & \\emph{{entropy bound $H(p)$, any shape}} & \\emph{{{H:.2f}}} & -- & \\emph{{{fmt(lb)}}} & -- \\\\")
        if c != CHAINS[-1]:
            lines.append("\\midrule")
    A.write_tex("entropy", "\n".join(lines) + "\n")

    lines = []
    for period in PERIODS:
        for a in ADOPT:
            cells = []
            for c in CHAINS:
                x = next(y for y in rot if y["chain"] == c and int(y["period"]) == period and float(y["adoption"]) == a)
                cells.append(" & ".join(fmt(float(x[k])) for k in ("uxmss", "bxmss23", "rs_fixed", "rs_refit")))
            lines.append(f"{period} & {a * 100:.0f}\\% & " + " & ".join(cells) + " \\\\")
        if period != PERIODS[-1]:
            lines.append("\\midrule")
    A.write_tex("rotation", "\n".join(lines) + "\n")

    lines = []
    for x in [y for y in bs if y["chain"] == "btc"]:
        e = next(y for y in bs if y["chain"] == "eth" and y["scheme"] == x["scheme"])
        name = x["scheme"].replace("^23", "$^{23}$")
        bold = name.startswith("SHRINCS-RS")
        row = [f"{name} (ours)" if bold else name, fmt(float(x["vbytes"])), fmt(float(x["gb_per_year"]), 1),
               fmt(float(x["btc_per_year_2"]), 1), fmt(float(x["btc_per_year_10"]), 1),
               fmt(float(e["gb_per_year"]), 1), fmt(float(e["gas"]))]
        if bold:
            row = [f"\\textbf{{{v}}}" for v in row]
        lines.append(" & ".join(row) + " \\\\")
    A.write_tex("blockspace", "\n".join(lines) + "\n")

    lines = []
    for c in CHAINS:
        first = True
        for x in [y for y in prv if y["chain"] == c]:
            lines.append(f"{LABEL[c] if first else ''} & {x['shape'].replace('^23', '$^{23}$')} & "
                         f"{int(x['distinct_depths'])} & {abs(float(x['H_depth'])):.2f} & {abs(float(x['I_K_D'])):.2f} \\\\")
            first = False
        lines.append(f" & \\emph{{reference: entropy of a signer's total uses $H(K)$}} & -- & -- & "
                     f"\\emph{{{float(prv[[y['chain'] for y in prv].index(c)]['H_K']):.2f}}} \\\\")
        if c != CHAINS[-1]:
            lines.append("\\midrule")
    A.write_tex("privacy", "\n".join(lines) + "\n")

    # macros
    m = {}
    for c in CHAINS:
        e = {x["tree"]: x for x in ent if x["chain"] == c}
        own, other = e[f"RS {c}-{A.TRAIN}"], e[f"RS {'eth' if c == 'btc' else 'btc'}-{A.TRAIN}"]
        m[f"{c}H"] = f"{float(own['H']):.2f}"
        m[f"{c}KLin"] = f"{float(e[f'RS {c}-12m']['kl']):.2f}"
        m[f"{c}KLone"] = f"{float(own['kl']):.2f}"
        m[f"{c}KLcross"] = f"{float(other['kl']):.2f}"
        m[f"{c}Bound"] = fmt(float(own["bound_bps"]))
        m[f"{c}BoundGap"] = fmt(float(own["bps"]) - float(own["bound_bps"]))
        m[f"{c}BXkl"] = f"{float(e['BXMSS-23']['kl']):.2f}"
        rf = {(int(x["period"]), float(x["adoption"])): x for x in rot if x["chain"] == c}
        m[f"{c}RotFullRefit"] = fmt(float(rf[(1, 1.0)]["rs_refit"]))
        m[f"{c}RotFullUX"] = fmt(float(rf[(1, 1.0)]["uxmss"]))
        m[f"{c}RotFullFixed"] = fmt(float(rf[(1, 1.0)]["rs_fixed"]))
        m[f"{c}RotHalfFixed"] = fmt(float(rf[(256, 0.5)]["rs_fixed"]))
        m[f"{c}RotHalfRefit"] = fmt(float(rf[(256, 0.5)]["rs_refit"]))
        m[f"{c}RotHalfUX"] = fmt(float(rf[(256, 0.5)]["uxmss"]))
        b = {x["scheme"]: x for x in bs if x["chain"] == c}
        rsb, fa = b["SHRINCS-RS-2^23"], b["Falcon-512"]
        m[f"{c}GBsaved"] = fmt(float(fa["gb_per_year"]) - float(rsb["gb_per_year"]), 1)
        m[f"{c}GBrs"] = fmt(float(rsb["gb_per_year"]), 1)
        m[f"{c}GBfalcon"] = fmt(float(fa["gb_per_year"]), 1)
        m[f"{c}GBux"] = fmt(float(b["SHRINCS-UXMSS"]["gb_per_year"]), 1)
        p = {x["shape"]: x for x in prv if x["chain"] == c}
        for k, s in (("UX", "SHRINCS-UXMSS"), ("BX", "SHRINCS-BXMSS-23"), ("RS", "SHRINCS-RS-2^23")):
            m[f"{c}Leak{k}"] = f"{abs(float(p[s]['I_K_D'])):.2f}"
        m[f"{c}HK"] = f"{float(p['SHRINCS-RS-2^23']['H_K']):.2f}"
    b = {x["scheme"]: x for x in bs if x["chain"] == "btc"}
    for r in FEERATES:
        m[f"btcFeeSaved{['Low', 'High'][FEERATES.index(r)]}"] = fmt(
            float(b["Falcon-512"][f"btc_per_year_{r}"]) - float(b["SHRINCS-RS-2^23"][f"btc_per_year_{r}"]), 1)
    e = {x["scheme"]: x for x in bs if x["chain"] == "eth"}
    m["ethGasRS"], m["ethGasFalcon"] = fmt(float(e["SHRINCS-RS-2^23"]["gas"])), fmt(float(e["Falcon-512"]["gas"]))
    m["ethGasUX"] = fmt(float(e["SHRINCS-UXMSS"]["gas"]))
    (A.PAPER / "numbers_ext.tex").write_text(
        "% generated by scripts/make_paper_extensions.py -- do not edit\n"
        + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in m.items()), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    ent = A.cached("entropy", args.force, compute_entropy)
    prv = A.cached("privacy", args.force, compute_privacy)
    strategies = [r for r in A.read_csv(A.ROOT / "results/bigquery_pretest/strategies.csv")
                  if r["portfolio"] == "all" and r["policy"] == A.REVEAL]
    for r in strategies:
        r["p_loss"] = str(float(r["p_loss"]))
    bs = A.cached("blockspace", args.force, lambda: compute_blockspace(A.read_csv(A.DATA / "baselines.csv"), strategies))
    rot = A.cached("rotation", args.force, compute_rotation)
    entb = A.cached("entropy_budget", args.force, compute_entropy_budget)
    fig_entropy_budget(entb)
    fig_rotation(rot)
    tables(ent, entb, rot, bs, prv)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
