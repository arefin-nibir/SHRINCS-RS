import math
import unittest

from pqc_bench.model import REGISTER, REVEAL, ReuseHistogram, analyse, dual_leaf_profiles
from pqc_bench.model.reuse import CostProfile, key_cost, spec_profiles
from pqc_bench.model.shrincs import (
    STATELESS_SIGNATURE,
    LeafSchedule,
    bip_profiles,
    bxmss,
    huffman_lengths,
    reuse_shaped,
    reuse_shaped_profile,
    stateful_size,
    survival_weights,
    uxmss,
)


class BipConstantsTest(unittest.TestCase):
    def test_spec_bounds(self):
        # SHRINCS_SF_SIGNATURE_SIZE_MIN / _MAX of the draft BIP
        self.assertEqual(stateful_size(1), 548)
        self.assertEqual(stateful_size(255), 4619)
        self.assertEqual(stateful_size(20), 854)
        self.assertLess(stateful_size(255), STATELESS_SIGNATURE)  # shapes distinguishable by length
        with self.assertRaises(ValueError):
            stateful_size(256)

    def test_uxmss_grows_16_or_17_bytes_and_exhausts_after_depth_plus_one(self):
        u = uxmss()
        steps = {u.marginal(q + 1) - u.marginal(q) for q in range(1, 255)}
        self.assertEqual(steps, {16, 17})
        self.assertEqual(u.q_star, 256)
        self.assertEqual(u.marginal(256), u.marginal(255))  # last two signatures equal
        self.assertEqual(u.marginal(257), STATELESS_SIGNATURE)

    def test_bxmss_constant(self):
        b = bxmss(8)
        self.assertEqual(b.q_star, 256)
        self.assertEqual(b.total(10), 10 * stateful_size(8))
        self.assertEqual(b.total(300), 256 * stateful_size(8) + 44 * STATELESS_SIGNATURE)

    def test_schedule_rejects_non_tree(self):
        with self.assertRaises(ValueError):
            LeafSchedule(((1, 3),))  # three leaves at depth 1 violate Kraft

    def test_fractional_total(self):
        b = bxmss(4)
        self.assertAlmostEqual(b.total(2.5), 2.5 * stateful_size(4))


class HuffmanTest(unittest.TestCase):
    def test_lengths_known_example(self):
        # weights 8,4,2,1,1 -> lengths 1,2,3,4,4
        self.assertEqual(huffman_lengths([8, 4, 2, 1, 1]), [1, 2, 3, 4, 4])
        self.assertEqual(huffman_lengths([1, 1, 1, 1]), [2, 2, 2, 2])

    def test_kraft_equality_and_optimal_vs_bruteforce_shapes(self):
        w = [50, 20, 9, 9, 5, 3, 2, 1, 1]
        L = huffman_lengths(w)
        self.assertAlmostEqual(sum(2.0 ** -x for x in L), 1.0)
        cost = sum(a * b for a, b in zip(w, L))
        for alt in ([1, 2, 3, 4, 5, 6, 7, 8, 8], [4, 4, 4, 4, 4, 4, 4, 1, 4]):  # chain; any other valid tree
            if sum(2.0 ** -x for x in alt) <= 1:
                self.assertLessEqual(cost, sum(a * b for a, b in zip(w, sorted(alt))))

    def test_survival_weights(self):
        h = ReuseHistogram("t", "t", uses=(1.0, 3.0, 4.5), keys=(10.0, 2.0, 1.0))
        self.assertEqual(survival_weights(h, 6), [13.0, 3.0, 3.0, 1.0, 0.5, 0.0])

    def test_reuse_shaped_beats_both_prescribed_shapes_in_sample(self):
        h = ReuseHistogram("t", "t", uses=(1.0, 2.0, 10.0, 200.0, 5000.0), keys=(10_000.0, 2000.0, 300.0, 20.0, 2.0))
        rs = reuse_shaped(h, 2 ** 12)
        self.assertEqual(rs.q_star, 2 ** 12)

        def total(s):
            return sum(n * s.total(u) for u, n in zip(h.uses, h.keys))
        self.assertLess(total(rs), total(bxmss(12)))
        self.assertLess(total(reuse_shaped(h, 256)), total(uxmss()))
        self.assertEqual(rs.marginal(1), stateful_size(rs.runs[0][0]))
        self.assertLessEqual(rs.max_depth, 255)

    def test_tail_floor_bounds_depth(self):
        h = ReuseHistogram("t", "t", uses=(1.0, 40.0), keys=(1000.0, 1.0))
        self.assertGreater(reuse_shaped(h, 2 ** 12, tail_floor=False).max_depth,
                           reuse_shaped(h, 2 ** 12, tail_floor=True).max_depth)


class ProfileIntegrationTest(unittest.TestCase):
    def test_default_spec_profiles_are_bip(self):
        names = [p.name for p in spec_profiles()]
        self.assertIn("SHRINCS-UXMSS", names)
        self.assertIn("SHRINCS-BXMSS-20", names)

    def test_dual_leaf_switch_point_on_schedule(self):
        ux = bip_profiles()[0]
        falcon = CostProfile("Falcon-512", "t", public_key_size=897, signature_size=655)
        (d,) = dual_leaf_profiles([ux, falcon])
        q = d.switch_point(REVEAL)
        self.assertLessEqual(ux.growth.marginal(q) + 48, 1552)
        self.assertGreater(ux.growth.marginal(q + 1) + 48, 1552)
        bx = bip_profiles()[1]
        # every BXMSS-20 leaf beats Falcon; the switch only happens once the 2^20 leaves are spent
        self.assertEqual(dual_leaf_profiles([bx, falcon])[0].switch_point(REVEAL), 2 ** 20)
        self.assertFalse(math.isinf(d.switch_point(REVEAL)))

    def test_analyse_runs_with_reuse_shaped_profile(self):
        h = ReuseHistogram("t", "t", uses=(1.0, 3.0, 100.0), keys=(500.0, 50.0, 2.0))
        rs = reuse_shaped_profile(h, 2 ** 10, "t")
        r = analyse([rs, *bip_profiles()], h, 0.05, policies=(REVEAL, REGISTER))
        rows = {(x["policy"], x["algorithm"]): x["bytes_per_signature"] for x in r.per_scheme}
        self.assertLess(rows[(REVEAL, rs.name)], rows[(REVEAL, "SHRINCS-BXMSS-20")])
        self.assertTrue(all(isinstance(v, float) for v in rows.values()))
        self.assertGreater(key_cost(rs, 5, REVEAL), 0)
