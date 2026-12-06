"""Compact (block) and data-free (Elias-delta) tree shapes: numbers and table for the paper.

    python scripts/make_paper_universal.py

Block shape: leaf q (1-based) lies in block b = floor(log2 q); the 2^b leaves of block b form a balanced
subtree whose root is at depth l_b, so leaf q has depth l_b + b. Kraft: sum_b 2^{-l_b} <= 1; unused Kraft
mass is filled with dummy sibling hashes (no key generation). For L = 2^K leaves, blocks 0..K-1 are full
and block K holds the single leaf q = 2^K.
  block (trained): l_b = Huffman code lengths of block weights W_b (training month, tail floor as RS)
  Elias delta (data-free): l_b = 2 floor(log2(b + 1)) + 1, i.e. depth(q) = Elias-delta length of q.

Outputs: paper/data/universal.csv, paper/tables/universal.tex, paper/numbers_univ.tex.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze_bytype as T  # noqa: E402
import make_paper_assets as A  # noqa: E402
import make_paper_extensions as E  # noqa: E402
import make_paper_review as R  # noqa: E402

from pqc_bench.model.shrincs import (LeafSchedule, _profile, bxmss, huffman_lengths, reuse_shaped,  # noqa: E402
                                      survival_weights)

K = 23
L = 2 ** K
FALCON = 1552.21


def block_schedule(lb: list[int]) -> LeafSchedule:
    runs: dict[int, int] = {}
    for b in range(K):
        runs[lb[b] + b] = runs.get(lb[b] + b, 0) + 2 ** b
    runs[lb[K] + K] = runs.get(lb[K] + K, 0) + 1
    return LeafSchedule(tuple(sorted(runs.items())))


def delta_lengths() -> list[int]:
    return [2 * int(math.floor(math.log2(b + 1))) + 1 for b in range(K + 1)]


def block_lengths(train) -> list[int]:
    w = np.asarray(survival_weights(train, L))
    floor = w[w > 0].min()
    w = np.maximum(w, floor)
    W = [float(w[(1 << b) - 1:min(L, (1 << (b + 1)) - 1)].sum()) for b in range(K + 1)]
    order = sorted(range(K + 1), key=lambda b: -W[b])
    lens = huffman_lengths([W[b] for b in order])
    lb = [0] * (K + 1)
    for b, l in zip(order, lens):
        lb[b] = l
    return lb


SCENARIOS = [
    ("12 months (main test)", lambda c: A.hist(c, "12m")),
    ("1-month window", lambda c: A.hist(c, "1m")),
    ("3-month window", lambda c: A.hist(c, "3m")),
    ("Top 100 keys removed", lambda c: R.drop_top(A.hist(c, "12m"), 100)),
    ("Top 10,000 keys removed", lambda c: R.drop_top(A.hist(c, "12m"), 10000)),
    ("Heavy keys rotate every 256 uses", lambda c: E.rotate(A.hist(c, "12m"), 1.0, 256)),
    ("Heavy keys rotate every use", lambda c: E.rotate(A.hist(c, "12m"), 1.0, 1)),
]


def _kv(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "," in line and not line.startswith("#"):
            k, v = line.split(",", 1)
            out.setdefault(k.strip(), v.strip())
    return out


def block_signer() -> dict[str, str]:
    """Measured log-space signer (scripts/bench/shrincs_block_signer.c): results/block_signer_*.txt."""
    sha = _kv(A.ROOT / "results" / "block_signer_2p23_delta.txt")
    val = (A.ROOT / "results" / "block_signer_validate.txt").read_text(encoding="utf-8")
    assert val.count("auth_path_failures,0") == 2 and "SCHEDULE_FAIL" in val, "validation run incomplete"
    assert sha["auth_path_failures"] == "0"
    state = max(int(v) for k, v in (ln.split(",", 1) for ln in val.splitlines() if ln.startswith("total_state_bytes")))
    worst = int(sha["max_leaf_computations_per_sig"])
    return {"blkStateKiB": f"{max(state, int(sha['total_state_bytes'])) / 1024:.1f}", "blkWorstLeaves": str(worst),
            "blkWorstCompr": f"{worst * 522:,}".replace(",", "{,}"), "blkMeanMs": f"{float(sha['mean_update_ms']):.2f}",
            "blkPnnMs": f"{float(sha['p999_update_ms']):.2f}", "blkPninetynineMs": f"{float(sha['p99_update_ms']):.2f}",
            "blkTimedSigs": f"{int(sha['signatures']):,}".replace(",", "{,}")}


def main() -> int:
    delta_s = block_schedule(delta_lengths())
    delta = _profile("d", delta_s)
    bx = _profile("b", bxmss(23))
    rows, macros = [], {}
    trees = {}
    for c in A.CHAINS:
        train = A.hist(c, A.TRAIN)
        trees[c] = (_profile("r", reuse_shaped(train, L)), _profile("k", block_schedule(block_lengths(train))))
    for label, make in SCENARIOS:
        row = {"scenario": label}
        for c in A.CHAINS:
            h = make(c)
            rs, blk = trees[c]
            row.update({f"{c}_bx": A.bps(bx, h), f"{c}_rs": A.bps(rs, h), f"{c}_block": A.bps(blk, h),
                        f"{c}_delta": A.bps(delta, h)})
        rows.append(row)
        print(label, {k: round(v, 1) for k, v in row.items() if k != "scenario"}, flush=True)

    # Theorem check, leakage and summary on the main test window
    for c in A.CHAINS:
        test = A.hist(c, "12m")
        w = E.weights(test, L)
        p = w / w.sum()
        H = E.entropy_bits(p)
        md = float((p * E.depth_array(delta_s)).sum())
        main_row = rows[0]
        rs, blk, dl = main_row[f"{c}_rs"], main_row[f"{c}_block"], main_row[f"{c}_delta"]
        macros.update({
            f"{c}Delta": A.fmt(dl), f"{c}DeltaVsRS": A.pct(dl / rs - 1), f"{c}DeltaVsFalcon": A.pct(dl / FALCON - 1),
            f"{c}DeltaVsBX": A.pct(dl / main_row[f"{c}_bx"] - 1), f"{c}Block": A.fmt(blk),
            f"{c}BlockGap": f"{blk - rs:.1f}", f"{c}DeltaDepth": f"{md:.2f}", f"{c}DeltaExcess": f"{md - H:.2f}",
            f"{c}DeltaSlack": f"{2 * math.log2(H + 1) + 1:.1f}",
            f"{c}DeltaLeak": f"{R.leakage(delta_s, test):.2f}",
        })
        print(c, "H", round(H, 2), "delta mean depth", round(md, 2), "bound", round(H + 2 * math.log2(H + 1) + 1, 2))
    ratios = [r[f"{c}_delta"] / r[f"{c}_rs"] - 1 for r in rows for c in A.CHAINS]
    macros["deltaMaxLoss"] = f"{max(ratios) * 100:.1f}"
    macros["deltaMaxGain"] = f"{-min(ratios) * 100:.1f}"

    # Bitcoin output types (trees trained on each type's own training month)
    H = T.load(A.BQ / "btc_reuse_bytype.csv")
    for t, tag in (("pubkeyhash", "Pkh"), ("witness_v1_taproot", "Tr"), ("key-revealing", "AllKey")):
        macros[f"type{tag}Delta"] = A.fmt(A.bps(delta, H[(t, "test")]))
    macros.update(block_signer())
    A.write_csv(A.DATA / "universal.csv", rows)

    lines = []
    for r in rows:
        cells = [r["scenario"]]
        for c in A.CHAINS:
            best = min(r[f"{c}_rs"], r[f"{c}_block"], r[f"{c}_delta"])
            for k in ("rs", "block", "delta"):
                v = A.fmt(r[f"{c}_{k}"])
                cells.append(f"\\textbf{{{v}}}" if round(r[f"{c}_{k}"]) == round(best) else v)
        lines.append(" & ".join(cells) + " \\\\")
    A.write_tex("universal", "\n".join(lines) + "\n")
    (A.PAPER / "numbers_univ.tex").write_text(
        "% generated by scripts/make_paper_universal.py -- do not edit\n"
        + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in macros.items()), encoding="utf-8")
    print("delta l_b", delta_lengths())
    print("saved paper/data/universal.csv, paper/tables/universal.tex, paper/numbers_univ.tex")
    return 0


if __name__ == "__main__":
    sys.exit(main())
