"""Check that a reuse-shaped FXMSS tree is accepted by the UNMODIFIED SHRINCS verifier.

Uses the draft BIP's reference implementation (download it separately; it is
not vendored here):

    gh api repos/SHRINCS/shrincs-bip/tarball/main > shrincs-bip.tgz   # then extract
    python scripts/verify_custom_shape.py data/btc_window/144blk/btc_reuse.csv --leaves 256 --impl <shrincs-bip>/impl

The script
  1. builds the reuse-shaped tree (pqc_bench.model.shrincs.reuse_shaped) and
     places its leaves canonically (canonical Huffman codes = FXMSS node indices),
  2. generates a SHRINCS key whose sf_root is that tree's root, using the
     reference implementation's own WOTS+C, H and PRF primitives,
  3. signs with the leaves in depth order (the q-th signature uses the q-th
     shallowest leaf) and serialises exactly like ``shrincs_sign``,
  4. verifies every signature with the reference ``shrincs_verify`` and checks
     its length against the model's ``stateful_size``, plus negative tests.

It also reports the signer's cost per shape: key generation (shape-independent:
L WOTS+C keys, L-1 node hashes), and per-signature path recomputation for a
signer that caches nothing vs. one that caches the tree (2L-1 nodes x 16 B).
"""

from __future__ import annotations

import argparse
import importlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pqc_bench.model import load_histogram  # noqa: E402
from pqc_bench.model.shrincs import reuse_shaped, stateful_size, uxmss  # noqa: E402

CUSTOM_SHAPE = 2  # a reserved shape byte, used only for the signer's PRF domain separation


def canonical_positions(depths: list[int]) -> list[tuple[int, int]]:
    """(depth, index) of each leaf, depths non-decreasing; canonical Huffman codes.

    The code of a leaf read MSB-first is its root-to-leaf path, i.e. its FXMSS
    node index at that depth (children of node i are 2i and 2i+1).
    """
    if abs(sum(2.0 ** -d for d in depths) - 1.0) > 1e-12:
        raise ValueError("tree must be full (Kraft equality) to have a well-defined root")
    out, code, prev = [], 0, depths[0]
    for i, d in enumerate(depths):
        if i:
            code = (code + 1) << (d - prev)
        out.append((d, code))
        prev = d
    assert out[-1][1] == 2 ** depths[-1] - 1  # last code is all ones: the tree is full
    return out


def subtree_leaves(positions: list[tuple[int, int]]) -> dict[tuple[int, int], int]:
    """Number of leaves under every node (depth, index): signer cost without caching."""
    count: dict[tuple[int, int], int] = {}
    for d, i in positions:
        for k in range(d + 1):
            node = (d - k, i >> k)
            count[node] = count.get(node, 0) + 1
    return count


def path_cost_uncached(positions, count) -> list[int]:
    """WOTS+C public keys to regenerate for each leaf's authentication path, no cache."""
    return [sum(count[(d - k, (i >> k) ^ 1)] for k in range(d)) for d, i in positions]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("histogram", type=Path, help="reuse histogram the tree is fitted to")
    ap.add_argument("--impl", type=Path, help="shrincs-bip/impl directory; omit to run only the cost analysis")
    ap.add_argument("--leaves", type=int, default=256)
    ap.add_argument("--sign", type=int, default=0, help="signatures to produce (default: all leaves)")
    args = ap.parse_args()

    schedule = reuse_shaped(load_histogram(args.histogram), args.leaves)
    depths = [d for d, c in schedule.runs for _ in range(c)]
    positions = canonical_positions(depths)
    print(f"reuse-shaped tree: {len(depths)} leaves, depths {depths[0]}..{depths[-1]}, runs {schedule.runs}")
    if args.impl:
        reference_check(args, depths, positions)
    signer_costs(depths, positions)
    return 0


def reference_check(args, depths, positions) -> None:
    sys.path.insert(0, str(args.impl.resolve()))
    ref = importlib.import_module("shrincs")
    hgt = ref.FXMSS_HEIGHT

    # ---- key generation with the reference primitives
    seed = bytes(range(48))
    sk_seed, sk_prf, pk_seed = seed[:16], seed[16:32], seed[32:48]
    t0 = time.perf_counter()
    sl_root = ref.xmss_node(sk_seed, 0, ref.SPHX_XMSS_HEIGHT, pk_seed, ref.SPHX_LAYER_COUNT - 1, 0)
    t_sl = time.perf_counter() - t0

    max_depth = depths[-1]
    t0 = time.perf_counter()
    nodes: dict[tuple[int, int], bytes] = {}
    for d, i in positions:  # leaves: WOTS+C public keys (PRF domain: custom shape, max depth)
        nodes[(d, i)] = ref.wots_c_pubkey_gen(sk_seed, pk_seed, hgt - d, i, False, max_depth)
    for d in range(max_depth, 0, -1):  # internal nodes, bottom-up
        for (dd, i) in [k for k in nodes if k[0] == d and k[1] % 2 == 0]:
            parent = (d - 1, i >> 1)
            if parent not in nodes:
                nodes[parent] = ref.H(pk_seed, ref.FxmssTree(hgt - d + 1, i >> 1), nodes[(d, i)] + nodes[(d, i + 1)])
    sf_root = nodes[(0, 0)]
    t_sf = time.perf_counter() - t0
    pk = pk_seed + sl_root + sf_root
    print(f"keygen: stateless root {t_sl:.1f}s, reuse-shaped stateful root {t_sf:.1f}s "
          f"({len(depths)} WOTS+C keys, {len(depths) - 1} node hashes), pk {len(pk)} B")

    # ---- sign in depth order, serialise like shrincs_sign, verify with shrincs_verify
    ctx = b"pqc-bench"
    n_sign = args.sign or len(positions)
    pick = sorted(set(range(min(n_sign, 8))) | set(range(len(positions) - 1, -1, -max(1, len(positions) // n_sign))))
    pick = pick[:n_sign] if args.sign else range(len(positions))
    ok = neg = 0
    rejected: dict[str, int] = {}
    pick = list(pick)
    neg_pick = set(pick[:: max(1, len(pick) // 16)]) | {pick[0], pick[-1]}  # spread over all depths
    t0 = time.perf_counter()
    for q in pick:
        d, i = positions[q]
        h = hgt - d
        msg = f"spend #{q + 1}".encode()
        bound = (0).to_bytes(1) + len(ctx).to_bytes(1) + ctx + sl_root + msg
        R = ref.PRF_msg_sf(sk_prf, pk_seed, h, i, bound)
        digest = ref.H_msg_sf(R, pk_seed, sf_root, h, i, bound)
        sig = ref.wots_c_sign(digest, sk_seed, pk_seed, h, i, False, max_depth)
        for k in range(d):  # authentication path from the cached tree
            sig += nodes[(d - k, (i >> k) ^ 1)]
        full = bytes([h]) + R + i.to_bytes(ref.ceildiv(min(d, 64), 8)) + sig
        assert len(full) == stateful_size(d), (q, len(full), stateful_size(d))
        assert ref.shrincs_verify(msg, full, ctx, pk), f"leaf {q} rejected"
        assert not ref.shrincs_verify(msg + b"x", full, ctx, pk)  # tampered message
        assert not ref.shrincs_verify(msg, full, b"other", pk)  # wrong context
        if q in neg_pick:
            neg += negative_tests(ref, msg, full, ctx, pk, d, i, rejected)
        ok += 1
    t_sign = time.perf_counter() - t0
    print(f"signed + verified {ok} signatures with the unmodified shrincs_verify "
          f"({t_sign / ok * 1000:.0f} ms per sign+3 verifies); lengths match stateful_size(depth)")
    print(f"negative tests: {neg} malformed signatures on {len(neg_pick)} leaves (depths "
          f"{min(positions[q][0] for q in neg_pick)}..{max(positions[q][0] for q in neg_pick)}), all rejected: "
          + ", ".join(f"{k} {v}" for k, v in rejected.items()))


def negative_tests(ref, msg, full, ctx, pk, d, i, rejected) -> int:
    """Malformed variants of a valid signature; every one must be rejected (returns how many were tried)."""
    nidx = ref.ceildiv(min(d, 64), 8)
    o_r, o_idx = 1, 1 + 16  # layout: height byte | R (16 B) | index | WOTS+C | auth path (16 B per level)
    o_wots = o_idx + nidx
    o_auth = len(full) - 16 * d

    def flip(b: bytes, pos: int) -> bytes:
        return b[:pos] + bytes([b[pos] ^ 0x01]) + b[pos + 1:]

    cases = {
        "wrong root": (msg, full, pk[:-16] + bytes(16)),
        "other key": (msg, full, pk[:16] + pk[16:32] + flip(pk[32:], 0)),
        "replayed on other message": (b"another spend", full, pk),
        "R bit flip": (msg, flip(full, o_r), pk),
        "WOTS+C bit flip": (msg, flip(full, o_wots + 5), pk),
        "WOTS+C last-byte flip": (msg, flip(full, o_auth - 1), pk),
        "truncated by 1 byte": (msg, full[:-1], pk),
        "extended by 1 byte": (msg, full + b"\x00", pk),
        "truncated by one path node": (msg, full[:-16], pk),
        "empty": (msg, b"", pk),
    }
    if d > 0:
        cases["auth-path bit flip"] = (msg, flip(full, o_auth + 16 * (d // 2)), pk)
        cases["wrong height byte"] = (msg, bytes([full[0] ^ 0x01]) + full[1:], pk)
        cases["wrong leaf index"] = (msg, full[:o_idx] + (i ^ 1).to_bytes(nidx) + full[o_wots:], pk)
        if i + 1 < 2 ** min(d, 64) and (i + 1).bit_length() <= 8 * nidx:
            cases["index + 1"] = (msg, full[:o_idx] + (i + 1).to_bytes(nidx) + full[o_wots:], pk)
    for name, (m, s, p) in cases.items():
        try:
            accepted = ref.shrincs_verify(m, s, ctx, p)
        except Exception:  # a crash on malformed input also counts as rejection, but is reported
            accepted = False
            name += " (exception)"
        assert not accepted, f"malformed signature accepted: {name} (depth {d}, index {i})"
        rejected[name] = rejected.get(name, 0) + 1
    return len(cases)


def signer_costs(depths, positions) -> None:
    """Uncached path rebuild = L - 1 leaf keygens for EVERY shape: the sibling subtrees
    along a root-to-leaf path partition all other leaves. Checked by brute force on
    small trees; larger trees only report the identity (the brute force is memory-heavy)."""
    L = len(depths)
    w_depth = sum(depths) / L
    print(f"\nsigner/verifier cost (L = {L:,} leaves): keygen = {L:,} WOTS+C keys + {L - 1:,} node hashes for any shape;"
          f" uncached signing rebuilds {L - 1:,} leaves for any shape; verify = WOTS+C + depth node hashes"
          f" (mean leaf depth {w_depth:.1f})")
    if L > 2 ** 16:
        return
    print("brute-force check (WOTS+C keygens to rebuild one auth path, no cache):")
    shapes = {"reuse-shaped": positions}
    if len(depths) == 256:
        u = uxmss()
        ud = [d for d, c in u.runs for _ in range(c)]
        shapes["UXMSS-255"] = canonical_positions(ud)
        shapes["BXMSS-8"] = canonical_positions([8] * 256)
    elif (len(depths) & (len(depths) - 1)) == 0:
        e = len(depths).bit_length() - 1
        shapes[f"BXMSS-{e}"] = canonical_positions([e] * len(depths))
    for name, pos in shapes.items():
        cost = path_cost_uncached(pos, subtree_leaves(pos))
        print(f"  {name:13s} first sig {cost[0]:>7,}  mean {sum(cost) / len(cost):>9,.0f}  max {max(cost):>7,}")
    print(f"  with the tree cached ({2 * len(depths) - 1} nodes x 16 B = {(2 * len(depths) - 1) * 16 / 1024:.0f} KiB), "
          "signing is one WOTS+C signature for every shape")


if __name__ == "__main__":
    sys.exit(main())
