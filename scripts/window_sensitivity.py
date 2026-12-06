"""Window-length sensitivity of the reuse-adaptive results.

Collection windows truncate each key's reuse, so this script re-runs the reuse
analysis on every snapshot of a checkpointed collection (all windows end at
the same block) and tabulates how the key numbers move as the window grows.

    python scripts/window_sensitivity.py data/eth_window results/window_eth.csv
    python scripts/window_sensitivity.py data/btc_window results/window_btc.csv --state-loss 0 0.05

A reuse-shaped SHRINCS tree (``SHRINCS-RS``, see pqc_bench/model/shrincs.py) is
added, trained on ``--train`` (default: the shortest snapshot, so longer windows
are out-of-sample; pass another chain's histogram for a cross-chain test).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pqc_bench.cli import _cost_profiles  # noqa: E402  (same scheme set as the CLI)
from pqc_bench.model import (  # noqa: E402
    REGISTER, REVEAL, analyse, dual_leaf_profiles, load_histogram, load_profiles, reuse_shaped_profile,
)
from pqc_bench.reporting import _table  # noqa: E402
from pqc_bench.storage import write_rows  # noqa: E402


def snapshots(root: Path) -> list[tuple[int, Path]]:
    found = []
    for d in root.iterdir():
        m = re.fullmatch(r"(\d+)blk", d.name)
        hist = next(d.glob("*_reuse.csv"), None)
        if m and hist:
            found.append((int(m.group(1)), hist))
    if not found:
        raise SystemExit(f"no <n>blk/*_reuse.csv snapshots under {root}")
    return sorted(found)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("snapshot_root", type=Path)
    ap.add_argument("out_csv", type=Path)
    ap.add_argument("--benchmark", type=Path, default=Path("results/benchmark_results.csv"))
    ap.add_argument("--state-loss", type=float, nargs="+", default=[0.0, 0.05])
    ap.add_argument("--train", type=Path, help="reuse histogram the SHRINCS-RS tree is fitted to")
    ap.add_argument("--leaves", type=int, default=2 ** 20, help="SHRINCS-RS leaf budget (keygen cost)")
    args = ap.parse_args()

    profiles = load_profiles(args.benchmark)
    snaps = snapshots(args.snapshot_root)
    train = load_histogram(args.train or snaps[0][1])
    rs = reuse_shaped_profile(train, args.leaves)
    print(f"SHRINCS-RS: {args.leaves} leaves, trained on {train.source}")
    rows = []
    for portfolio in ("conservative", "all"):
        cost = [*_cost_profiles(profiles, portfolio), rs]
        # dual-leaf pairs with a SHRINCS primary only (the others are dominated and slow the search)
        duals = [d for d in dual_leaf_profiles(cost) if d.primary.name.startswith("SHRINCS")]
        for blocks, hist_path in snaps:
            h = load_histogram(hist_path)
            tail_share = h.share_of_signatures_above(1023)  # beyond XMSS capacity
            for p_loss in args.state_loss:
                report = analyse(cost, h, p_loss, duals=duals)
                for policy in (REVEAL, REGISTER):
                    s = {r.strategy: r for r in report.strategies if r.policy == policy}
                    plain = {r["algorithm"]: r["bytes_per_signature"] for r in report.per_scheme
                             if r["policy"] == policy and r["kind"] != "dual-leaf"}
                    single = s["single"].bytes_per_signature
                    rows.append({
                        "blocks": blocks, "portfolio": portfolio, "p_loss": p_loss, "policy": policy,
                        "keys": int(h.total_keys), "signatures": int(h.signatures),
                        "sig_share_keys_over_1023_uses": round(tail_share, 4),
                        "best_single": s["single"].schemes, "best_single_B": round(single, 1),
                        "shrincs_uxmss_B": plain["SHRINCS-UXMSS"], "shrincs_bxmss20_B": plain["SHRINCS-BXMSS-20"],
                        "shrincs_rs_B": plain[rs.name], "rs_train": train.source,
                        "dual_leaf": s["dual-leaf"].schemes, "dual_leaf_B": round(s["dual-leaf"].bytes_per_signature, 1),
                        "dual_vs_single": round(s["dual-leaf"].bytes_per_signature / single - 1, 4),
                        "two_class_B": round(s["two-class"].bytes_per_signature, 1),
                        "two_class_rule": s["two-class"].detail,
                        "oracle_B": round(s["oracle"].bytes_per_signature, 1),
                    })
    write_rows(args.out_csv, rows)

    show = [r for r in rows if r["policy"] == REVEAL or r["portfolio"] == "all"]
    print(_table(
        ["blocks", "portf.", "p_loss", "policy", "sigs", ">1023", "best single", "UXMSS", "BXMSS20", "RS",
         "dual", "Δdual", "oracle"],
        [[str(r["blocks"]), r["portfolio"][:5], f"{r['p_loss']:g}", r["policy"], f"{r['signatures']:,}",
          f"{r['sig_share_keys_over_1023_uses']:.1%}", f"{r['best_single']} {r['best_single_B']:,.0f}",
          f"{r['shrincs_uxmss_B']:,.0f}", f"{r['shrincs_bxmss20_B']:,.0f}", f"{r['shrincs_rs_B']:,.0f}",
          f"{r['dual_leaf_B']:,.0f}", f"{r['dual_vs_single']:+.1%}", f"{r['oracle_B']:,.0f}"] for r in show]))
    print(f"\nSaved {args.out_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
