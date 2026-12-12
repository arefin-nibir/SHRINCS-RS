"""Numerical checks of the paper's Proposition 1 and Theorems 1-2, including boundary cases.

* huffman_lengths (in-place Moffat-Katajainen) gives the same expected length as a
  reference heap Huffman code, satisfies Kraft equality and returns non-decreasing depths;
* Theorem 1: E_p[d] = H(p) + D(p || 2^-d) for any full tree; Huffman has D < 1;
* Theorem 2: the Elias-delta block shape (as built by scripts/make_paper_universal.py)
  satisfies Kraft, matches eq. (delta), and E_p[d] <= H(p) + 2 log2(H(p)+1) + 1 for every
  non-increasing p, including near point masses, uniform, geometric, Zipf and random
  monotone distributions; the bound is tight for the point mass.
"""

from __future__ import annotations

import heapq
import math
import random
import unittest

from pqc_bench.model.shrincs import huffman_lengths


def H(p):
    return -sum(x * math.log2(x) for x in p if x > 0)


def normalise(w):
    s = sum(w)
    return [x / s for x in w]


def heap_huffman_cost(w):
    """Reference: expected code length of a Huffman code = sum of merged weights."""
    h = [x for x in w]
    heapq.heapify(h)
    cost = 0.0
    while len(h) > 1:
        a, b = heapq.heappop(h), heapq.heappop(h)
        cost += a + b
        heapq.heappush(h, a + b)
    return cost


def delta_depth(q: int) -> int:  # eq. (delta)
    b = q.bit_length() - 1
    return b + 2 * ((b + 1).bit_length() - 1) + 1


def delta_block_depths(K: int) -> list[int]:
    """Leaf depths of the Elias-delta block shape with L = 2^K leaves, as built for the paper."""
    lb = [2 * int(math.floor(math.log2(b + 1))) + 1 for b in range(K + 1)]
    depths = []
    for b in range(K):
        depths += [lb[b] + b] * (2 ** b)
    depths.append(lb[K] + K)  # leaf q = 2^K is the only used leaf of block K
    return depths


def monotone_families(L: int, rng: random.Random):
    yield "near point mass", [1.0] + [1e-12] * (L - 1)
    yield "two leaves used", [1.0, 1.0] + [1e-15] * (L - 2)
    yield "uniform", [1.0] * L
    for r in (0.01, 0.3, 0.5, 0.9, 0.99, 0.999):
        yield f"geometric {r}", [r ** q for q in range(L)]
    for s in (0.5, 1.0, 1.1, 1.5, 2.0, 3.0):
        yield f"Zipf {s}", [1 / (q + 1) ** s for q in range(L)]
    yield "survival of Zipf-1.1 reuse", [sum(1 / k ** 2.1 for k in range(q, L + 1)) for q in range(1, L + 1)]
    for t in range(40):  # random non-increasing, mixtures of steps and heavy tails
        w = sorted((rng.random() ** rng.choice([1, 3, 10, 30]) for _ in range(L)), reverse=True)
        yield f"random monotone {t}", w


class HuffmanTest(unittest.TestCase):
    def test_matches_reference_and_kraft(self):
        rng = random.Random(1)
        for n in [2, 3, 4, 5, 7, 16, 33, 100, 257, 1000]:
            for _ in range(30):
                w = sorted((rng.random() ** rng.choice([1, 5, 20]) + rng.choice([0, 0, 1e-9]) for _ in range(n)),
                           reverse=True)
                if rng.random() < 0.3:  # many ties
                    w = sorted((round(x, 1) + 0.01 for x in w), reverse=True)
                d = huffman_lengths(w)
                self.assertEqual(len(d), n)
                self.assertEqual(d, sorted(d))
                self.assertAlmostEqual(sum(2.0 ** -x for x in d), 1.0, places=12)
                self.assertAlmostEqual(sum(a * b for a, b in zip(w, d)), heap_huffman_cost(w),
                                       delta=1e-9 * sum(w) * max(d))

    def test_rejects_degenerate(self):
        with self.assertRaises(ValueError):
            huffman_lengths([1.0])
        with self.assertRaises(ValueError):
            huffman_lengths([0.1, 0.5])


class TheoremsTest(unittest.TestCase):
    def test_theorem1_identity_and_huffman_excess(self):
        rng = random.Random(2)
        for name, w in monotone_families(512, rng):
            p = normalise(w)
            d = huffman_lengths(w)
            Ed = sum(a * b for a, b in zip(p, d))
            D = sum(a * math.log2(a / 2.0 ** -b) for a, b in zip(p, d) if a > 0)
            self.assertAlmostEqual(Ed, H(p) + D, places=9, msg=name)
            self.assertGreaterEqual(D, -1e-12, name)
            self.assertLess(D, 1.0, name)
            # (iii): a tree fitted to p' loses exactly D(p || r_p') on p
            d2 = huffman_lengths(sorted(normalise([x * (1 + rng.random()) for x in w]), reverse=True))
            Ed2 = sum(a * b for a, b in zip(p, d2))
            D2 = sum(a * math.log2(a / 2.0 ** -b) for a, b in zip(p, d2) if a > 0)
            self.assertAlmostEqual(Ed2 - H(p), D2, places=9, msg=name)

    def test_delta_shape(self):
        for K in range(1, 24):
            d = delta_block_depths(K)
            self.assertEqual(len(d), 2 ** K)
            self.assertEqual(d, [delta_depth(q) for q in range(1, 2 ** K + 1)])
            self.assertLessEqual(sum(2.0 ** -x for x in d), 1.0)
            self.assertEqual(d, sorted(d))

    def test_theorem2_bound(self):
        rng = random.Random(3)
        for L in (2, 3, 8, 64, 1024, 4096):
            d = [delta_depth(q) for q in range(1, L + 1)]
            for name, w in monotone_families(L, rng):
                p = normalise(w)
                h = H(p)
                Ed = sum(a * b for a, b in zip(p, d))
                bound = h + 2 * math.log2(h + 1) + 1
                self.assertLessEqual(Ed, bound + 1e-9, f"{name}, L={L}")
                self.assertGreaterEqual(Ed, h - 1e-9, f"{name}, L={L}")  # Theorem 1 (i)
        # the point mass attains the bound: E[d] = d_1 = 1 = H + 2 log2(H+1) + 1 at H = 0
        self.assertEqual(delta_depth(1), 1)

    def test_theorem2_needs_monotonicity(self):
        """The hypothesis matters: mass on a single late leaf breaks the bound."""
        L = 1024
        p = [0.0] * L
        p[-1] = 1.0
        Ed = delta_depth(L)
        self.assertGreater(Ed, H(p) + 2 * math.log2(H(p) + 1) + 1)


if __name__ == "__main__":
    unittest.main()
