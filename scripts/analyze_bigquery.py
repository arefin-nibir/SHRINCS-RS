"""Month-scale analysis of reuse-shaped SHRINCS trees on BigQuery histograms.

    python scripts/analyze_bigquery.py data/bigquery results/bigquery

Expects ``<chain>_reuse_<n>m.csv`` files (see docs/bigquery/README.md). Writes
  shape_transfer.csv  bytes/sig of BXMSS-20 and reuse-shaped trees, every
                      (train window, test window) pair across both chains
  leaf_budget.csv     BXMSS vs reuse-shaped over leaf budgets 2^8..2^24,
                      trained on the shortest window and tested on the longest
  strategies.csv      full strategy comparison (single / dual-leaf / oracle)
                      per window, 0% and 5% state loss
Peak memory stays below ~1 GB (the 2^24 budget is the largest step).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pqc_bench.cli import _cost_profiles  # noqa: E402
from pqc_bench.model import (  # noqa: E402
    REVEAL, analyse, dual_leaf_profiles, load_histogram, load_profiles, reuse_shaped_profile,
)
from pqc_bench.model.reuse import ReuseHistogram, key_cost  # noqa: E402
from pqc_bench.model.shrincs import _profile, bxmss, reuse_shaped  # noqa: E402
from pqc_bench.reporting import _table  # noqa: E402
from pqc_bench.storage import write_rows  # noqa: E402


def histograms(root: Path) -> dict[str, ReuseHistogram]:
    found = {}
    for f in root.glob("*_reuse_*m.csv"):
        m = re.fullmatch(r"(btc|eth)_reuse_(\d+)m\.csv", f.name)
        if m:
            found[(m.group(1), int(m.group(2)))] = load_histogram(f)
    if not found:
        raise SystemExit(f"no <chain>_reuse_<n>m.csv files under {root}")
    return {f"{c}-{n}m": found[(c, n)] for c, n in sorted(found)}


def bps(profile, h: ReuseHistogram, policy: str = REVEAL) -> float:
    return sum(n * key_cost(profile, u, policy) for u, n in zip(h.uses, h.keys)) / h.signatures


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("hist_dir", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--benchmark", type=Path, default=Path("results/benchmark_results.csv"))
    ap.add_argument("--leaves", type=int, default=2 ** 20)
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    H = histograms(args.hist_dir)
    names = list(H)
    print("histograms:", ", ".join(f"{k} ({H[k].signatures:,.0f} sigs, {H[k].total_keys:,.0f} keys)" for k in names))

    # 1. shape transfer: train on every window, test on every window
    bx = _profile("SHRINCS-BXMSS-20", bxmss(20))
    rows = [{"train": "(none) BXMSS-20", **{t: round(bps(bx, H[t]), 1) for t in names}}]
    for tr in names:
        rs = _profile("rs", reuse_shaped(H[tr], args.leaves))
        rows.append({"train": tr, **{t: round(bps(rs, H[t]), 1) for t in names}})
    write_rows(args.out_dir / "shape_transfer.csv", rows)
    print(f"\nReuse-shaped tree ({args.leaves:,} leaves): bytes/signature, reveal policy (rows: trained on)")
    print(_table(["trained on", *names], [[r["train"], *(f"{r[t]:,.0f}" for t in names)] for r in rows]))

    # 2. leaf budget: train on each chain's shortest window, test on its longest
    budget_rows = []
    for chain in ("btc", "eth"):
        wins = [k for k in names if k.startswith(chain)]
        if len(wins) < 2:
            continue
        wins.sort(key=lambda k: int(k.split("-")[1][:-1]))
        tr, te = H[wins[0]], H[wins[-1]]
        for e in (8, 12, 16, 18, 20, 22, 24):
            b = bps(_profile("b", bxmss(e)), te)
            r = bps(_profile("r", reuse_shaped(tr, 2 ** e)), te)
            budget_rows.append({"chain": chain, "train": wins[0], "test": wins[-1], "leaves_log2": e,
                                "bxmss_B": round(b, 1), "reuse_shaped_B": round(r, 1),
                                "saving": round(r / b - 1, 4)})
    if budget_rows:
        write_rows(args.out_dir / "leaf_budget.csv", budget_rows)
        print("\nLeaf budget (trained on the shortest window, tested on the longest):")
        print(_table(["chain", "leaves", "BXMSS", "reuse-shaped", "saving"],
                     [[r["chain"], f"2^{r['leaves_log2']}", f"{r['bxmss_B']:,.0f}", f"{r['reuse_shaped_B']:,.0f}",
                       f"{r['saving']:+.1%}"] for r in budget_rows]))

    # 3. full strategy comparison per window (tree trained on the same chain's shortest window)
    profiles = load_profiles(args.benchmark)
    strat_rows = []
    for chain in ("btc", "eth"):
        wins = sorted((k for k in names if k.startswith(chain)), key=lambda k: int(k.split("-")[1][:-1]))
        if not wins:
            continue
        rs = reuse_shaped_profile(H[wins[0]], args.leaves, wins[0])
        for portfolio in ("conservative", "all"):
            cost = [*_cost_profiles(profiles, portfolio), rs]
            duals = [d for d in dual_leaf_profiles(cost) if d.primary.name.startswith("SHRINCS")]
            for w in wins:
                for p_loss in (0.0, 0.05):
                    rep = analyse(cost, H[w], p_loss, duals=duals)
                    for s in rep.strategies:
                        strat_rows.append({"window": w, "portfolio": portfolio, "p_loss": p_loss,
                                           "policy": s.policy, "strategy": s.strategy, "schemes": s.schemes,
                                           "bytes_per_signature": round(s.bytes_per_signature, 1),
                                           "detail": s.detail, "rs_trained_on": wins[0]})
    write_rows(args.out_dir / "strategies.csv", strat_rows)
    show = [r for r in strat_rows if r["portfolio"] == "all" and r["policy"] == REVEAL]
    print("\nStrategies (all schemes, reveal policy):")
    print(_table(["window", "p_loss", "strategy", "schemes", "B/sig"],
                 [[r["window"], f"{r['p_loss']:g}", r["strategy"], r["schemes"][:48],
                   f"{r['bytes_per_signature']:,.0f}"] for r in show]))
    print(f"\nSaved shape_transfer.csv, leaf_budget.csv, strategies.csv in {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
