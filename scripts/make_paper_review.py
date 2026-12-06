"""Analyses added in response to an internal review (run after make_paper_extensions.py).

    python scripts/make_paper_review.py            # compute (cached) + render
    python scripts/make_paper_review.py --force    # recompute the cached CSVs

1. policy    -- every scheme under both key policies (reveal vs. register), both chains
2. topk      -- robustness: drop the k most-used keys from the test year
3. bootstrap -- Poisson bootstrap over keys: confidence intervals for SHRINCS-RS
4. pareto    -- privacy/size trade-off: cheapest trees with few distinct depths
5. signing   -- signer memory vs. worst-case recomputation for a cached-frontier traversal

Outputs: paper/data/{policy,topk,bootstrap,pareto,signing}.csv, paper/figures/pareto.{pdf,png},
paper/tables/{policy,topk,pareto,signing}.tex and paper/numbers_rev.tex.
"""

from __future__ import annotations

import argparse
import functools
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_paper_assets as A  # noqa: E402
import make_paper_extensions as E  # noqa: E402

from pqc_bench.cli import _cost_profiles  # noqa: E402
from pqc_bench.model import REVEAL, analyse, load_profiles  # noqa: E402
from pqc_bench.model.reuse import REGISTER, ReuseHistogram, key_cost  # noqa: E402
from pqc_bench.model.shrincs import (  # noqa: E402
    LeafSchedule, _profile, bxmss, reuse_shaped, survival_weights, uxmss,
)

plt = A.plt
CHAINS, LABEL, fmt = A.CHAINS, A.LABEL, A.fmt
L23 = 2 ** 23
def _native() -> dict[str, float]:
    """Measured timings from scripts/bench/shrincs_native.c (results/native_bench_*.txt)."""
    out: dict[str, float] = {}
    per_leaf = []
    for f in sorted((A.ROOT / "results").glob("native_bench_*.txt")):
        for line in f.read_text(encoding="utf-8").splitlines():
            parts = line.split(",")
            if parts[0] == "per_leaf_us":
                per_leaf.append(float(parts[1]))
            elif parts[0] == "keygen":
                lg = parts[1].split("=")[1]
                th = parts[2].split("=")[1]
                out[f"keygen_{lg}_{th}"] = float(parts[4])
            elif parts[0] == "rebuild":
                out[f"rebuild_{parts[1].split('=')[1]}"] = float(parts[3])
    out["per_leaf_us"] = sorted(per_leaf)[len(per_leaf) // 2]  # median over runs
    return out


NATIVE = _native()
US_PER_LEAF = NATIVE["per_leaf_us"]  # measured single-core native time per leaf (WOTS+C keygen + T_sf)
NODE = 16  # bytes per tree node (n = 16)


@functools.lru_cache(maxsize=None)
def rs_tree(c: str) -> LeafSchedule:
    return reuse_shaped(A.hist(c, A.TRAIN), L23)


# ------------------------------------------------------------------ 1. both key policies

POLICY_SCHEMES = ("Falcon-512", "ML-DSA-44", "SNOVA-24-5-4", "SHRINCS-UXMSS", "SHRINCS-BXMSS-23", "SHRINCS-RS-2^23")


def compute_policy():
    profiles = load_profiles(A.ROOT / "results/benchmark_results.csv")
    rows = []
    for c in CHAINS:
        h = A.hist(c, "12m")
        cost = [p for p in _cost_profiles(profiles, "all") if p.name != "SHRINCS-BXMSS-20"]
        cost += [_profile("SHRINCS-BXMSS-23", bxmss(23)), _profile("SHRINCS-RS-2^23", rs_tree(c))]
        rep = analyse(cost, h, 0.0)
        for policy in (REVEAL, REGISTER):
            per = {r["algorithm"]: r for r in rep.per_scheme if r["policy"] == policy}
            strat = {s.strategy: s for s in rep.strategies if s.policy == policy}
            row = {"chain": c, "policy": policy}
            for name in POLICY_SCHEMES:
                v = per[name]["bytes_per_signature"]
                row[name] = float(v) if v != "" else math.inf
                row[f"{name}_rot"] = per[name]["rotation_period"]
            row["best_single"] = strat["single"].schemes
            row["best_single_bps"] = strat["single"].bytes_per_signature
            row["oracle_bps"] = strat["oracle"].bytes_per_signature
            rows.append(row)
            print(f"    {c} {policy}: RS {row['SHRINCS-RS-2^23']:.0f}, best {row['best_single']} "
                  f"{row['best_single_bps']:.0f}", flush=True)
    return rows


# ------------------------------------------------------------------ 2. top-k exclusion

TOPK = (0, 10, 100, 1000, 10000)


def drop_top(h: ReuseHistogram, k: int) -> ReuseHistogram:
    pairs = sorted(zip(h.uses, h.keys), reverse=True)
    out, left = [], float(k)
    for u, n in pairs:
        take = min(n, left)
        left -= take
        if n - take > 0:
            out.append((u, n - take))
    out.sort()
    return ReuseHistogram(f"{h.name}-top{k}", h.source, tuple(u for u, _ in out), tuple(n for _, n in out))


def compute_topk():
    rows = []
    for c in CHAINS:
        test0, train0 = A.hist(c, "12m"), A.hist(c, A.TRAIN)
        fixed = _profile("r", rs_tree(c))
        for k in TOPK:
            test = drop_top(test0, k)
            refit = fixed if k == 0 else _profile("r", reuse_shaped(drop_top(train0, k), L23))
            rows.append({"chain": c, "k": k, "sig_share_removed": 1 - test.signatures / test0.signatures,
                         "uxmss": A.bps(_profile("u", uxmss()), test), "bxmss23": A.bps(_profile("b", bxmss(23)), test),
                         "rs_fixed": A.bps(fixed, test), "rs_refit": A.bps(refit, test), "falcon": 1552.21})
            print(f"    {c} top-{k}", flush=True)
    return rows


# ------------------------------------------------------------------ 3. bootstrap

B = 2000


def compute_bootstrap():
    rng = np.random.default_rng(20261205)
    rows = []
    for c in CHAINS:
        h = A.hist(c, "12m")
        rs = _profile("r", rs_tree(c))
        n = np.array(h.keys)
        u = np.array(h.uses)
        cost = np.array([key_cost(rs, x, REVEAL) for x in h.uses])
        stats = []
        for _ in range(B):
            w = rng.poisson(n)
            stats.append(float((w * cost).sum() / (w * u).sum()))
        stats = np.array(stats)
        point = float((n * cost).sum() / (n * u).sum())
        lo, hi = np.percentile(stats, [2.5, 97.5])
        rows.append({"chain": c, "point": point, "lo": float(lo), "hi": float(hi), "sd": float(stats.std()),
                     "vs_falcon_lo": lo / 1552.21 - 1, "vs_falcon_hi": hi / 1552.21 - 1,
                     "vs_bx_lo": lo / 950 - 1, "vs_bx_hi": hi / 950 - 1})
        print(f"    {c}: {point:.1f} [{lo:.1f}, {hi:.1f}]", flush=True)
    return rows


# ------------------------------------------------------------------ 4. privacy / size Pareto

def grouped_trees(c: str):
    """Trees whose leaves take at most m distinct depths: contiguous groups of the SHRINCS-RS
    depth runs, each group at one depth (Shannon depth, then greedy use of Kraft slack).
    Unused Kraft mass is filled with dummy sibling hashes, which cost no key generation."""
    train = A.hist(c, A.TRAIN)
    w = np.asarray(survival_weights(train, L23), dtype=np.float64)
    w = np.maximum(w, w[w > 0].min())
    runs = list(rs_tree(c).runs)
    ends = np.cumsum([cnt for _, cnt in runs])
    starts = np.concatenate([[0], ends[:-1]])
    cw = np.concatenate([[0.0], np.cumsum(w)])
    Wtot = cw[-1]
    R = len(runs)

    def grp(i, j):  # runs i..j-1
        C = int(ends[j - 1] - starts[i])
        W = float(cw[ends[j - 1]] - cw[starts[i]])
        d = max(math.ceil(math.log2(C)), math.ceil(math.log2(C * Wtot / W) - 1e-12))
        return C, W, d

    out = []
    INF = float("inf")
    best = [[INF] * (R + 1) for _ in range(R + 1)]
    arg = [[-1] * (R + 1) for _ in range(R + 1)]
    best[0][0] = 0.0
    for m in range(1, R + 1):
        for j in range(1, R + 1):
            for i in range(m - 1, j):
                if best[m - 1][i] == INF:
                    continue
                C, W, d = grp(i, j)
                v = best[m - 1][i] + W * d
                if v < best[m][j]:
                    best[m][j], arg[m][j] = v, i
        if best[m][R] == INF:
            continue
        cuts, j, mm = [], R, m
        while mm > 0:
            i = arg[mm][j]
            cuts.append((i, j))
            j, mm = i, mm - 1
        groups = [list(grp(i, j)) for i, j in reversed(cuts)]
        # greedy: spend Kraft slack on the heaviest per-step gains
        while True:
            slack = 1.0 - sum(C * 2.0 ** -d for C, _, d in groups)
            cand = [(W, g) for g, (C, W, d) in enumerate(groups)
                    if d - 1 >= math.ceil(math.log2(C)) and C * 2.0 ** -d <= slack + 1e-15]
            if not cand:
                break
            _, g = max(cand)
            groups[g][2] -= 1
        merged: dict[int, int] = {}
        for C, _, d in groups:
            merged[d] = merged.get(d, 0) + C
        out.append((m, LeafSchedule(tuple(sorted(merged.items())))))
    return out


def leakage(s: LeafSchedule, h: ReuseHistogram) -> float:
    S = h.signatures
    tot = np.zeros(len(s.runs) + 1)
    cond = 0.0
    for u, n in zip(h.uses, h.keys):
        cnt = np.array(E.ordinal_counts(s, u))
        tot += n * cnt
        cond += n * u / S * E.entropy_bits(cnt / cnt.sum())
    return abs(E.entropy_bits(tot / tot.sum()) - cond)


def compute_pareto():
    rows = []
    for c in CHAINS:
        test = A.hist(c, "12m")
        for m, s in grouped_trees(c):
            rows.append({"chain": c, "tree": f"{m} groups", "depths": len(s.runs), "leaves": s.q_star,
                         "bps": A.bps(_profile("g", s), test), "leak": leakage(s, test)})
            print(f"    {c} m={m}: {rows[-1]['bps']:.1f} B, {rows[-1]['leak']:.2f} bits", flush=True)
        for name, s in (("SHRINCS-RS", rs_tree(c)), ("SHRINCS-BXMSS-23", bxmss(23)), ("SHRINCS-UXMSS", uxmss())):
            rows.append({"chain": c, "tree": name, "depths": len(s.runs), "leaves": s.q_star,
                         "bps": A.bps(_profile("g", s), test), "leak": leakage(s, test)})
    return rows


# ------------------------------------------------------------------ 5. signer memory / time

SIGN_S = (4, 6, 8, 10, 12, 14, 16)


def level_sizes(s: LeafSchedule):
    """Subtree leaf counts per level for the canonical layout (leaves leftmost at each depth)."""
    leaves_at = dict(s.runs)
    D = s.max_depth
    widths, N = [], 1
    for t in range(D + 1):
        widths.append(N)
        N = 2 * (N - leaves_at.get(t, 0))
    sizes = [None] * (D + 1)
    nxt = None
    for t in range(D, -1, -1):
        l_t = leaves_at.get(t, 0)
        arr = np.ones(widths[t], dtype=np.int64)
        if widths[t] > l_t:
            arr[l_t:] = nxt[0::2] + nxt[1::2]
        sizes[t] = arr
        nxt = arr
    return sizes, leaves_at


def compute_signing():
    rows = []
    for name, s in (("SHRINCS-RS-2^23", rs_tree("btc")), ("SHRINCS-BXMSS-23", bxmss(23))):
        sizes, leaves_at = level_sizes(s)
        L = s.q_star
        assert int(sizes[0][0]) == L
        rows.append({"tree": name, "s": "full", "cache_nodes": 2 * L - 1, "worst_leaves": 0, "amortized_leaves": 0})
        for e in SIGN_S:
            m = 2 ** e
            cached, worst = 0, 0
            for t in range(len(sizes) - 1):
                cur, l_t = sizes[t], leaves_at.get(t, 0)
                big = cur >= m
                cached += int(big.sum())
                internal_big = np.where(big[l_t:])[0]  # internal nodes that are cached
                if internal_big.size:
                    ch = sizes[t + 1]
                    a, b = ch[2 * internal_big], ch[2 * internal_big + 1]
                    unc = np.where(a < m, a, 0) + np.where(b < m, b, 0)
                    cached += int((a < m).sum() + (b < m).sum())  # store the roots of uncached children
                    worst = max(worst, int(unc.max()))
            cached += int((sizes[-1] >= m).sum())
            rows.append({"tree": name, "s": e, "cache_nodes": cached + 2 * m, "worst_leaves": worst,
                         "amortized_leaves": 2})
        rows.append({"tree": name, "s": "none", "cache_nodes": s.max_depth, "worst_leaves": L - 1,
                     "amortized_leaves": L - 1})
        print(f"    {name} done", flush=True)
    return rows


# ------------------------------------------------------------------ figure, tables, macros

def fig_pareto(rows):
    fig, axes = plt.subplots(1, 2, figsize=(A.COL2, 2.5), sharey=True)
    for ax, c in zip(axes, CHAINS):
        r = [x for x in rows if x["chain"] == c and x["tree"].endswith("groups")]
        ax.plot([float(x["leak"]) for x in r], [float(x["bps"]) for x in r], marker="o", ms=3,
                label="fewest-depth trees (ours)", **A.STYLE["SHRINCS-RS (ours)"])
        for name, key in (("SHRINCS-RS", "SHRINCS-RS (ours)"), ("SHRINCS-BXMSS-23", "SHRINCS-BXMSS")):
            x = next(y for y in rows if y["chain"] == c and y["tree"] == name)
            st = A.STYLE[key]
            ax.scatter([float(x["leak"])], [float(x["bps"])], s=36, color=st["color"], zorder=5,
                       marker={"SHRINCS-RS": "*", "SHRINCS-BXMSS-23": "s", "SHRINCS-UXMSS": "D"}[name])
            ax.annotate(name.replace("SHRINCS-", ""), (float(x["leak"]), float(x["bps"])), textcoords="offset points",
                        xytext=(5, 5), fontsize=7, color=A.INK2)
        ax.set_ylim(760, 975)
        ax.set_xlim(-0.1, 2.7)
        for x in r:
            g = int(x["tree"].split()[0])
            if g in (1, 2, 3, 4, 8):
                ax.annotate(f"m={g}", (float(x["leak"]), float(x["bps"])), textcoords="offset points",
                            xytext=(-3, -11), ha="right", fontsize=6.5, color=A.MUTED)
        ax.set_title(f"{LABEL[c]}, 12 months", loc="left", color=A.INK)
        ax.set_xlabel("activity leaked per signature, $I(K;D)$ (bits)")
    axes[0].set_ylabel("bytes per signature")
    axes[0].legend(loc="upper right")
    A._save(fig, "pareto")
    plt.close(fig)


def tables(policy, topk, boot, pareto, signing):
    orc = {(r['window'].split('-')[0], r['policy']): float(r['bytes_per_signature'])
           for r in A.read_csv(A.ROOT / 'results/bigquery_pretest/strategies.csv')
           if r['portfolio'] == 'all' and float(r['p_loss']) == 0 and r['strategy'] == 'oracle'}
    for r in policy:
        r['oracle_bps'] = orc[(r['chain'], r['policy'])]
    lines = []
    for c in CHAINS:
        first = True
        for pol, lab in ((REVEAL, "key on every spend"), (REGISTER, "key registered once")):
            r = next(x for x in policy if x["chain"] == c and x["policy"] == pol)
            cells = []
            for n in POLICY_SCHEMES:
                v = float(r[n])
                cell = "--" if math.isinf(v) else fmt(v)
                if n == "SHRINCS-RS-2^23":
                    cell = f"\\textbf{{{cell}}}"
                cells.append(cell)
            lines.append(f"{LABEL[c] if first else ''} & {lab} & " + " & ".join(cells)
                         + f" & {fmt(float(r['oracle_bps']))} \\\\")
            first = False
        if c != CHAINS[-1]:
            lines.append("\\midrule")
    A.write_tex("policy", "\n".join(lines) + "\n")

    lines = []
    for k in TOPK:
        cells = []
        for c in CHAINS:
            r = next(x for x in topk if x["chain"] == c and int(x["k"]) == k)
            cells.append(f"{float(r['sig_share_removed']) * 100:.1f}\\% & {fmt(float(r['uxmss']))} & "
                         f"{fmt(float(r['rs_fixed']))} & {fmt(float(r['rs_refit']))}")
        lines.append(f"{fmt(k)} & " + " & ".join(cells) + " \\\\")
    A.write_tex("topk", "\n".join(lines) + "\n")

    lines = []
    for c in CHAINS:
        first = True
        for x in [y for y in pareto if y["chain"] == c and y["tree"].endswith("groups")]:
            if int(x["tree"].split()[0]) not in (1, 2, 3, 4, 6, 8, 12):
                continue
            lines.append(f"{LABEL[c] if first else ''} & {x['tree'].replace(' groups', '')} & {int(x['depths'])} & "
                         f"{float(x['leak']):.2f} & {fmt(float(x['bps']))} \\\\")
            first = False
        x = next(y for y in pareto if y["chain"] == c and y["tree"] == "SHRINCS-RS")
        lines.append(f" & \\emph{{SHRINCS-RS (Huffman)}} & \\emph{{{int(x['depths'])}}} & \\emph{{{float(x['leak']):.2f}}} & "
                     f"\\emph{{{fmt(float(x['bps']))}}} \\\\")
        if c != CHAINS[-1]:
            lines.append("\\midrule")
    A.write_tex("pareto", "\n".join(lines) + "\n")

    lines = []
    rs_rows = {str(x["s"]): x for x in signing if x["tree"] == "SHRINCS-RS-2^23"}
    bx_rows = {str(x["s"]): x for x in signing if x["tree"] == "SHRINCS-BXMSS-23"}
    for key in ["full", *[str(e) for e in SIGN_S], "none"]:
        lab = {"full": "full tree cached", "none": "no cache"}.get(key, f"$m=2^{{{key}}}$")
        cells = []
        for r in (rs_rows[key], bx_rows[key]):
            mem = float(r["cache_nodes"]) * NODE
            if mem >= 2 ** 20:
                mem_s = fmt(mem / 2 ** 20) + r"\,MiB"
            elif mem >= 1024:
                mem_s = fmt(mem / 2 ** 10) + r"\,KiB"
            else:
                mem_s = fmt(mem) + r"\,B"
            worst = float(r["worst_leaves"]) * US_PER_LEAF / 1e3  # ms
            if worst == 0:
                w_s = "0"
            elif worst >= 1e3:
                w_s = fmt(worst / 1e3, 1) + r"\,s"
            else:
                w_s = fmt(worst, 1) + r"\,ms"
            cells.append(f"{mem_s} & {fmt(float(r['worst_leaves']))} & {w_s}")
        lines.append(f"{lab} & " + " & ".join(cells) + " \\\\")
    A.write_tex("signing", "\n".join(lines) + "\n")

    m = {}
    for c in CHAINS:
        b = next(x for x in boot if x["chain"] == c)
        m[f"{c}CIlo"], m[f"{c}CIhi"] = f"{float(b['lo']):.0f}", f"{float(b['hi']):.0f}"
        m[f"{c}CIFalconLo"] = f"{-float(b['vs_falcon_hi']) * 100:.1f}"
        m[f"{c}CIFalconHi"] = f"{-float(b['vs_falcon_lo']) * 100:.1f}"
        m[f"{c}CIBXLo"] = f"{-float(b['vs_bx_hi']) * 100:.1f}"
        m[f"{c}CIBXHi"] = f"{-float(b['vs_bx_lo']) * 100:.1f}"
        t = {int(x["k"]): x for x in topk if x["chain"] == c}
        m[f"{c}TopHundredShare"] = f"{float(t[100]['sig_share_removed']) * 100:.1f}"
        m[f"{c}TopHundredRS"] = fmt(float(t[100]["rs_fixed"]))
        m[f"{c}TopTenKShare"] = f"{float(t[10000]['sig_share_removed']) * 100:.1f}"
        m[f"{c}TopTenKRS"] = fmt(float(t[10000]["rs_fixed"]))
        m[f"{c}TopTenKRefit"] = fmt(float(t[10000]["rs_refit"]))
        m[f"{c}TopTenKUX"] = fmt(float(t[10000]["uxmss"]))
        for pol, tag in ((REVEAL, "Rev"), (REGISTER, "Reg")):
            r = next(x for x in policy if x["chain"] == c and x["policy"] == pol)
            m[f"{c}{tag}RS"] = fmt(float(r["SHRINCS-RS-2^23"]))
            m[f"{c}{tag}Best"] = fmt(float(r["best_single_bps"]))
            m[f"{c}{tag}BestName"] = r["best_single"]
            m[f"{c}{tag}Oracle"] = fmt(float(r["oracle_bps"]))
            m[f"{c}{tag}SNOVA"] = fmt(float(r["SNOVA-24-5-4"]))
            m[f"{c}{tag}Falcon"] = fmt(float(r["Falcon-512"]))
        p = {x["tree"]: x for x in pareto if x["chain"] == c}
        rs = float(p["SHRINCS-RS"]["bps"])
        for g in (2, 4):
            x = p[f"{g} groups"]
            m[f"{c}Par{'Two' if g == 2 else 'Four'}Leak"] = f"{float(x['leak']):.2f}"
            m[f"{c}Par{'Two' if g == 2 else 'Four'}Cost"] = f"{(float(x['bps']) / rs - 1) * 100:.1f}"
            m[f"{c}Par{'Two' if g == 2 else 'Four'}BPS"] = fmt(float(x["bps"]))
    r = {str(x["s"]): x for x in signing if x["tree"] == "SHRINCS-RS-2^23"}
    m["signTenMem"] = f"{float(r['10']['cache_nodes']) * NODE / 2 ** 10:,.0f}".replace(",", "{,}")
    m["signTenWorst"] = f"{float(r['10']['worst_leaves']) * US_PER_LEAF / 1e3:.0f}"
    m["signFullMem"] = f"{float(r['full']['cache_nodes']) * NODE / 2 ** 20:,.0f}"
    m["signNoneWorst"] = f"{float(r['none']['worst_leaves']) * US_PER_LEAF / 1e6:.0f}"
    m["usPerLeaf"] = f"{US_PER_LEAF:.1f}"
    m["signTenMeasured"] = f"{NATIVE['rebuild_1502']:.0f}"
    m["signTwelveMeasured"] = f"{NATIVE['rebuild_5756']:.0f}"
    m["kgTwentyThreeMulti"] = f"{NATIVE['keygen_23_12']:.0f}"
    m["kgTwentyThreeSingle"] = f"{NATIVE['keygen_23_1']:.0f}"
    m["kgTwentyMulti"] = f"{NATIVE['keygen_20_12']:.1f}"
    m["kgTwentySingle"] = f"{NATIVE['keygen_20_1']:.0f}"
    (A.PAPER / "numbers_rev.tex").write_text(
        "% generated by scripts/make_paper_review.py -- do not edit\n"
        + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in m.items()), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    signing = A.cached("signing", args.force, compute_signing)
    boot = A.cached("bootstrap", args.force, compute_bootstrap)
    pareto = A.cached("pareto", args.force, compute_pareto)
    policy = A.cached("policy", args.force, compute_policy)
    topk = A.cached("topk", args.force, compute_topk)
    fig_pareto(pareto)
    tables(policy, topk, boot, pareto, signing)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
