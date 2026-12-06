"""Multi-year backtest: does the result hold in every year, and how stale does a published tree get?

    python scripts/analyze_backtest.py

Inputs: data/bigquery/{btc,eth}_backtest_{2024_25,2023_24,2022_23}.csv from docs/bigquery/*_backtest_*.sql
(columns win,uses,keys; win in {train,test}). The paper's own year (2025-26: training month pre0, test 12m)
is always included. Missing years are skipped.

Per year and chain: a 2^23-leaf SHRINCS-RS tree and block shape trained on that year's training month, the
data-free Elias-delta tree, UXMSS, BXMSS-23 and Falcon-512, all on that year's 360-day test window.
Aging: the tree trained before an earlier year, applied unchanged to every later year.
Outputs (only when at least one earlier year is present): paper/data/backtest.csv, paper/tables/backtest.tex,
paper/tables/backtest_aging.tex, paper/numbers_bt.tex.
"""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_paper_assets as A  # noqa: E402
import make_paper_extensions as E  # noqa: E402
import make_paper_universal as U  # noqa: E402

from pqc_bench.model.reuse import ReuseHistogram  # noqa: E402
from pqc_bench.model.shrincs import _profile, bxmss, reuse_shaped, uxmss  # noqa: E402

YEARS = ("2022_23", "2023_24", "2024_25", "2025_26")  # oldest first
LABEL = {"2022_23": "2022--23", "2023_24": "2023--24", "2024_25": "2024--25", "2025_26": "2025--26"}
FALCON = 1552.21


def load(path: Path, chain: str, year: str) -> dict[str, ReuseHistogram]:
    acc: dict[str, dict[float, float]] = defaultdict(lambda: defaultdict(float))
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            acc[r["win"].strip()][float(r["uses"])] += float(r["keys"])
    out = {}
    for w, d in acc.items():
        items = sorted(d.items())
        out[w] = ReuseHistogram(f"{chain}-{year}-{w}", f"bigquery:{chain}_backtest_{year}:{w}",
                                tuple(u for u, _ in items), tuple(n for _, n in items))
    if set(out) != {"train", "test"}:
        sys.exit(f"{path}: expected win values 'train' and 'test', got {sorted(out)}")
    return out


def histograms() -> dict[tuple[str, str], dict[str, ReuseHistogram]]:
    H = {}
    for c in A.CHAINS:
        H[(c, "2025_26")] = {"train": A.hist(c, A.TRAIN), "test": A.hist(c, "12m")}
        for y in YEARS[:-1]:
            p = A.BQ / f"{c}_backtest_{y}.csv"
            if p.exists():
                H[(c, y)] = load(p, c, y)
    return H


def main() -> int:
    H = histograms()
    years = {c: [y for y in YEARS if (c, y) in H] for c in A.CHAINS}
    for c in A.CHAINS:
        print(f"{c}: years available {years[c]}")
    delta = _profile("d", U.block_schedule(U.delta_lengths()))
    ux, bx = _profile("u", uxmss()), _profile("b", bxmss(23))

    rows, trees = [], {}
    for c in A.CHAINS:
        for y in years[c]:
            train, test = H[(c, y)]["train"], H[(c, y)]["test"]
            rs = _profile("r", reuse_shaped(train, U.L))
            blk = _profile("k", U.block_schedule(U.block_lengths(train)))
            trees[(c, y)] = rs
            w = E.weights(test, U.L)
            row = {"chain": c, "year": y, "signatures": test.signatures, "keys": test.total_keys,
                   "single_use": test.keys[0] / test.total_keys if test.uses[0] == 1 else 0.0,
                   "over_1023": test.share_of_signatures_above(1023), "entropy": E.entropy_bits(w / w.sum()),
                   "uxmss": A.bps(ux, test), "bxmss23": A.bps(bx, test), "rs": A.bps(rs, test),
                   "block": A.bps(blk, test), "delta": A.bps(delta, test), "falcon": FALCON}
            rows.append(row)
            print(f"  {c} {y}: {row['signatures'] / 1e6:7.1f} M sigs, >2^10 {row['over_1023']:.1%}, "
                  f"H {row['entropy']:.2f}, UX {row['uxmss']:.0f}, BX {row['bxmss23']:.0f}, RS {row['rs']:.1f}, "
                  f"block {row['block']:.1f}, delta {row['delta']:.1f}", flush=True)

    aging = []
    for c in A.CHAINS:
        for i, yi in enumerate(years[c]):
            for yj in years[c][i + 1:]:
                test = H[(c, yj)]["test"]
                own = next(r["rs"] for r in rows if r["chain"] == c and r["year"] == yj)
                old = A.bps(trees[(c, yi)], test)
                aging.append({"chain": c, "trained": yi, "tested": yj, "old_tree": old, "own_tree": own,
                              "delta": next(r["delta"] for r in rows if r["chain"] == c and r["year"] == yj),
                              "loss": old / own - 1})
                print(f"  aging {c}: tree from {yi} on {yj}: {old:.1f} vs own {own:.1f} ({old / own - 1:+.1%})")

    if all(len(v) == 1 for v in years.values()):
        print("only the paper's own year is present; run docs/bigquery/*_backtest_*.sql to add earlier years")
        return 0

    A.write_csv(A.DATA / "backtest.csv", rows)
    A.write_csv(A.DATA / "backtest_aging.csv", aging)
    lines = []
    for c in A.CHAINS:
        if lines:
            lines.append("\\midrule")
        for k, r in enumerate(x for x in rows if x["chain"] == c):
            lines.append(" & ".join([
                ("Bitcoin" if c == "btc" else "Ethereum") if k == 0 else "", LABEL[r["year"]],
                A.fmt(r["signatures"] / 1e6, 1), f"{r['over_1023'] * 100:.1f}\\%", f"{r['entropy']:.2f}",
                A.fmt(r["uxmss"]), A.fmt(r["bxmss23"]),
                *[f"\\textbf{{{A.fmt(v)}}}" if v == min(r["rs"], r["delta"]) else A.fmt(v)
                  for v in (r["rs"], r["delta"])],
                A.pct(r["rs"] / FALCON - 1), A.pct(r["rs"] / r["bxmss23"] - 1)]) + " \\\\")
    A.write_tex("backtest", "\n".join(lines) + "\n")
    lines = []
    for a in aging:
        lines.append(" & ".join([("Bitcoin" if a["chain"] == "btc" else "Ethereum"), LABEL[a["trained"]],
                                 LABEL[a["tested"]], A.fmt(a["old_tree"]), A.fmt(a["own_tree"]),
                                 A.pct(a["loss"]), A.fmt(a["delta"])]) + " \\\\")
    A.write_tex("backtest_aging", "\n".join(lines) + "\n")

    m = {}
    for c in A.CHAINS:
        rs_c = [r for r in rows if r["chain"] == c]
        m[f"{c}BtYears"] = str(len(rs_c))
        m[f"{c}BtRSlo"], m[f"{c}BtRShi"] = A.fmt(min(r["rs"] for r in rs_c)), A.fmt(max(r["rs"] for r in rs_c))
        sav = [r["rs"] / FALCON - 1 for r in rs_c]
        m[f"{c}BtFalconLo"], m[f"{c}BtFalconHi"] = f"{-max(sav) * 100:.1f}", f"{-min(sav) * 100:.1f}"
        bxs = [r["rs"] / r["bxmss23"] - 1 for r in rs_c]
        m[f"{c}BtBXLo"], m[f"{c}BtBXHi"] = f"{-max(bxs) * 100:.1f}", f"{-min(bxs) * 100:.1f}"
        dv = [r["delta"] / r["rs"] - 1 for r in rs_c]
        m[f"{c}BtDeltaMax"] = f"{max(dv) * 100:.1f}"
        first, last = rs_c[0], rs_c[-1]
        m[f"{c}BtHeavyFirst"], m[f"{c}BtHeavyLast"] = (f"{first['over_1023'] * 100:.1f}",
                                                       f"{last['over_1023'] * 100:.1f}")
        m[f"{c}BtHFirst"], m[f"{c}BtHLast"] = f"{first['entropy']:.2f}", f"{last['entropy']:.2f}"
        m[f"{c}BtUXFirst"], m[f"{c}BtUXLast"] = A.fmt(first["uxmss"]), A.fmt(last["uxmss"])
        m[f"{c}BtDeltaWins"] = ("no", "one", "two", "three", "four")[sum(r["delta"] < r["rs"] for r in rs_c)]
        ag = [a for a in aging if a["chain"] == c]
        if ag:
            m[f"{c}BtAgingMax"] = f"{max(a['loss'] for a in ag) * 100:.1f}"
    (A.PAPER / "numbers_bt.tex").write_text(
        "% generated by scripts/analyze_backtest.py -- do not edit\n"
        + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in m.items()), encoding="utf-8")
    print("saved paper/data/backtest*.csv, paper/tables/backtest*.tex, paper/numbers_bt.tex")
    return 0


if __name__ == "__main__":
    sys.exit(main())
