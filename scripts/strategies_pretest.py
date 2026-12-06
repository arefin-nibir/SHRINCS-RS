"""Strategy comparison with SHRINCS-RS trained on a window that ends BEFORE the test window.

    python scripts/strategies_pretest.py data/bigquery results/bigquery_pretest [--train pre0] [--leaves 8388608]

Trains the reuse-shaped tree on ``<chain>_reuse_<train>.csv`` (default ``pre0``: the 30 days just before the
12-month test window, see docs/bigquery/README.md) and evaluates every strategy on ``<chain>_reuse_12m.csv``.
Same columns as results/bigquery_2p23/strategies.csv, so make_paper_assets.py can read either.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pqc_bench.cli import _cost_profiles  # noqa: E402
from pqc_bench.model import analyse, dual_leaf_profiles, load_histogram, load_profiles, reuse_shaped_profile  # noqa: E402
from pqc_bench.storage import write_rows  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("hist_dir", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--train", default="pre0")
    ap.add_argument("--test", default="12m")
    ap.add_argument("--leaves", type=int, default=2 ** 23)
    ap.add_argument("--benchmark", type=Path, default=Path("results/benchmark_results.csv"))
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    profiles = load_profiles(args.benchmark)
    rows = []
    for chain in ("btc", "eth"):
        train = load_histogram(args.hist_dir / f"{chain}_reuse_{args.train}.csv")
        test = load_histogram(args.hist_dir / f"{chain}_reuse_{args.test}.csv")
        rs = reuse_shaped_profile(train, args.leaves, f"{chain}-{args.train}")
        for portfolio in ("conservative", "all"):
            cost = [*_cost_profiles(profiles, portfolio), rs]
            duals = [d for d in dual_leaf_profiles(cost) if d.primary.name.startswith("SHRINCS")]
            for p_loss in (0.0, 0.05):
                rep = analyse(cost, test, p_loss, duals=duals)
                for s in rep.strategies:
                    rows.append({"window": f"{chain}-{args.test}", "portfolio": portfolio, "p_loss": p_loss,
                                 "policy": s.policy, "strategy": s.strategy, "schemes": s.schemes,
                                 "bytes_per_signature": round(s.bytes_per_signature, 1), "detail": s.detail,
                                 "rs_trained_on": f"{chain}-{args.train}"})
                print(f"{chain} {portfolio} p_loss={p_loss} done", flush=True)
    write_rows(args.out_dir / "strategies.csv", rows)
    print(f"saved {args.out_dir / 'strategies.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
