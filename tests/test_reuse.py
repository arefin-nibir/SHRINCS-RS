import hashlib
import hmac
import math
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from pqc_bench.algorithms import KeyPair, SignatureScheme
from pqc_bench.benchmark import BenchmarkError, run_benchmark
from pqc_bench.config import BenchmarkConfig
from pqc_bench.model.reuse import (
    REGISTER,
    REVEAL,
    CostProfile,
    Growth,
    ReuseHistogram,
    analyse,
    attach_fallback,
    cost_curve,
    key_cost,
    legacy_shrincs_profile,
    load_histogram,
    spec_profiles,
)

# fixed fixture (Delving-2025 formula, 32 B key) so the closed-form expectations below stay stable;
# the draft-BIP profiles are tested in test_shrincs.py
SHRINCS = replace(legacy_shrincs_profile(), public_key_size=32)
LMS = next(p for p in spec_profiles() if p.name.startswith("LMS"))
STATELESS = CostProfile("Stateless", "test", public_key_size=100, signature_size=600)
SLH = CostProfile("SLH-128s", "test", public_key_size=32, signature_size=7856)


class GrowthTest(unittest.TestCase):
    g = Growth(a=292, d=16, s_l=5776, t=16)

    def test_published_points(self):
        self.assertEqual(self.g.total(1), 324)  # "324-byte" first signature
        self.assertEqual(self.g.total(2), 324 + 340)
        self.assertEqual(self.g.q_star, 342)

    def test_caps_at_fallback(self):
        q = 342
        expected = q * 308 + 16 * q * (q + 1) / 2 + 58 * 5792
        self.assertAlmostEqual(self.g.total(400), expected)


class KeyCostTest(unittest.TestCase):
    def test_stateless_policies(self):
        self.assertEqual(key_cost(STATELESS, 5, REVEAL), 5 * 700)
        self.assertEqual(key_cost(STATELESS, 5, REGISTER), 100 + 5 * 600)

    def test_fixed_stateful_capacity(self):
        self.assertEqual(key_cost(LMS, 32, REVEAL), 32 * (1296 + 60))
        self.assertTrue(math.isinf(key_cost(LMS, 33, REVEAL)))  # reused address cannot rotate
        self.assertEqual(key_cost(LMS, 33, REGISTER), 2 * 60 + 33 * 1296)  # registry can rotate

    def test_growing_rotation(self):
        self.assertEqual(key_cost(SHRINCS, 3, REGISTER, rotate_every=1), 3 * (32 + 324))
        self.assertEqual(key_cost(SHRINCS, 3, REGISTER), 32 + 324 + 340 + 356)

    def test_state_loss(self):
        k, p = 4, 0.1
        normal = key_cost(SHRINCS, k, REVEAL)
        fallback = k * (5792 + 32)
        self.assertAlmostEqual(key_cost(SHRINCS, k, REVEAL, p_loss=p), 0.9 * normal + 0.1 * fallback)
        self.assertTrue(math.isinf(key_cost(LMS, 1, REVEAL, p_loss=p)))  # no fallback: unsafe
        lms_fb = attach_fallback([LMS], SLH)[0]
        self.assertAlmostEqual(key_cost(lms_fb, 1, REVEAL, p_loss=p), 0.9 * 1356 + 0.1 * (7856 + 60 + 32))
        self.assertEqual(key_cost(STATELESS, 2, REVEAL, p_loss=p), 1400)  # stateless unaffected


class AnalysisTest(unittest.TestCase):
    hist = ReuseHistogram("toy", "test", uses=(1.0, 2.0, 1000.0), keys=(1000.0, 100.0, 1.0))

    def test_strategy_ordering(self):
        r = analyse([STATELESS, SHRINCS, LMS], self.hist)
        for policy in (REVEAL, REGISTER):
            s = {x.strategy: x.bytes_per_signature for x in r.strategies if x.policy == policy}
            self.assertLessEqual(s["oracle"], s["two-class"] + 1e-9)
            self.assertLessEqual(s["two-class"], s["single"] + 1e-9)

    def test_reuse_awareness_beats_single_on_heavy_tail(self):
        r = analyse([STATELESS, SHRINCS], self.hist)
        s = {x.strategy: x for x in r.strategies if x.policy == REVEAL}
        self.assertLess(s["two-class"].bytes_per_signature, s["single"].bytes_per_signature)
        self.assertIn("SHRINCS", s["two-class"].schemes.split(" | ")[0])  # cheap path for light reuse

    def test_infeasible_share_reported(self):
        r = analyse([LMS, STATELESS], self.hist)
        lms = next(x for x in r.per_scheme if x["algorithm"] == LMS.name and x["policy"] == REVEAL)
        self.assertEqual(lms["bytes_per_signature"], "")
        self.assertAlmostEqual(lms["infeasible_signature_share"], 1000 / self.hist.signatures, places=5)

    def test_curve_and_loader(self):
        rows = cost_curve([STATELESS, LMS], REVEAL, max_uses=100, points=10)
        self.assertEqual(rows[0]["uses"], 1)
        self.assertEqual(rows[-1][LMS.name], "")  # beyond capacity
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "h.csv"
            p.write_text("uses,keys\n2,10\n1,90\n1500.5,1\n", encoding="utf-8")
            h = load_histogram(p)
            self.assertEqual(h.uses, (1.0, 2.0, 1500.5))
            self.assertAlmostEqual(h.signatures, 90 + 20 + 1500.5)

    def test_validation(self):
        with self.assertRaises(ValueError):
            ReuseHistogram("x", "t", uses=(0.5,), keys=(1,))


FALCON = CostProfile("Falcon-512", "test", public_key_size=897, signature_size=655)


class DualLeafTest(unittest.TestCase):
    def setUp(self):
        from pqc_bench.model.reuse import DualLeaf

        self.DualLeaf = DualLeaf
        self.sf = DualLeaf(SHRINCS, FALCON)  # path_bytes = 32

    def test_switch_points(self):
        # reveal: SHRINCS use q costs 292+16q+16+32 (pk); Falcon costs 655+897 = 1552
        self.assertEqual(self.sf.switch_point(REVEAL), 75)  # floor((1552-292-16-32)/16)
        self.assertEqual(self.sf.switch_point(REGISTER), 21)  # floor((655-292-16)/16)
        tiny = CostProfile("Tiny", "t", public_key_size=0, signature_size=100)
        self.assertEqual(self.DualLeaf(SHRINCS, tiny).switch_point(REVEAL), 0)
        huge = CostProfile("Huge", "t", public_key_size=0, signature_size=10_000)
        self.assertTrue(math.isinf(self.DualLeaf(SHRINCS, huge).switch_point(REVEAL)))
        self.assertEqual(self.DualLeaf(LMS, FALCON).switch_point(REVEAL), 32)  # 1356 <= 1552, capped by capacity

    def test_costs(self):
        g = SHRINCS.growth
        self.assertAlmostEqual(self.sf.cost(100, REVEAL), g.total(75) + 75 * 32 + 25 * 1552 + 100 * 32)
        self.assertAlmostEqual(self.sf.cost(30, REGISTER), 32 + g.total(21) + 897 + 9 * 655)
        self.assertAlmostEqual(self.sf.cost(10, REGISTER), 32 + g.total(10))  # Falcon key never registered
        self.assertAlmostEqual(self.sf.cost(5, REVEAL, state_lost=True), 5 * (1552 + 32))

    def test_dual_leaf_removes_capacity_infeasibility(self):
        lms_falcon = self.DualLeaf(LMS, FALCON)
        self.assertAlmostEqual(key_cost(lms_falcon, 40, REVEAL), 32 * 1356 + 8 * 1552 + 40 * 32)

    def test_dual_leaf_never_worse_than_its_leaves_beyond_path_cost(self):
        for k in (1, 10, 75, 76, 500, 50_000):
            dual = key_cost(self.sf, k, REVEAL)
            self.assertLessEqual(dual, min(key_cost(SHRINCS, k, REVEAL), key_cost(FALCON, k, REVEAL)) + 32 * k + 1e-6)

    def test_analysis_reports_dual_strategy(self):
        h = ReuseHistogram("toy", "test", uses=(1.0, 2.0, 1000.0), keys=(1000.0, 100.0, 1.0))
        r = analyse([SHRINCS, FALCON], h, duals=[self.sf])
        s = {x.strategy: x for x in r.strategies if x.policy == REVEAL}
        self.assertIn("dual-leaf", s)
        self.assertLess(s["dual-leaf"].bytes_per_signature, s["single"].bytes_per_signature)
        self.assertIn("first 75 uses", s["dual-leaf"].detail)

    def test_rotating_dual_leaf_on_registry(self):
        g = SHRINCS.growth
        # 10 uses, rotate every 4: three registered stateful keys (4, 4, 2 uses), Falcon never needed
        self.assertAlmostEqual(self.sf.cost(10, REGISTER, rotate_every=4),
                               3 * 32 + 2 * g.total(4) + g.total(2))
        # rotation is a registry option only
        self.assertAlmostEqual(self.sf.cost(100, REVEAL, rotate_every=4), self.sf.cost(100, REVEAL))
        self.assertEqual(self.sf.max_useful_rotation(), 22)  # switch point 21 + 1

    def test_rotating_dual_leaf_matches_rotating_shrincs_and_wins_under_loss(self):
        h = ReuseHistogram("toy", "test", uses=(1.0, 3.0, 50.0, 5000.0), keys=(1000.0, 200.0, 10.0, 1.0))
        for p_loss, cmp in ((0.0, "equal"), (0.05, "less")):
            r = analyse([SHRINCS, FALCON], h, p_loss, policies=(REGISTER,), duals=[self.sf])
            s = {x.strategy: x for x in r.strategies}
            shr = next(x for x in r.per_scheme if x["algorithm"] == SHRINCS.name)
            self.assertIn("rotated every", s["dual-leaf"].detail)
            if cmp == "equal":  # without loss the stateless leaf is never touched
                self.assertAlmostEqual(s["dual-leaf"].bytes_per_signature, shr["bytes_per_signature"], places=1)
            else:  # lost state falls back to Falcon instead of the 5.8 KB stateless SHRINCS path
                self.assertLess(s["dual-leaf"].bytes_per_signature, shr["bytes_per_signature"])


class _ToyStateful(SignatureScheme):
    """HMAC 'signature' with a hard per-key budget, to test key rotation in the harness."""

    name, family, nist_level, status = "Toy", "test", 1, "test"
    max_signatures_per_key = 3

    def generate_keypair(self) -> KeyPair:
        key = os.urandom(32)
        return KeyPair(hashlib.sha256(key).digest(), 32, {"key": key, "used": 0})

    def sign(self, keypair: KeyPair, message: bytes) -> bytes:
        state = keypair.handle
        if state["used"] >= self.max_signatures_per_key:
            raise BenchmarkError("one-time key reused")
        state["used"] += 1
        return hmac.new(state["key"], message, "sha256").digest()

    def verify(self, keypair: KeyPair, message: bytes, signature: bytes) -> bool:
        return hmac.compare_digest(hmac.new(keypair.handle["key"], message, "sha256").digest(), signature)


class StatefulHarnessTest(unittest.TestCase):
    def test_rotates_keys_and_verifies_with_the_signing_key(self):
        result = run_benchmark(_ToyStateful(), BenchmarkConfig(trials=10, warmup=2))
        self.assertEqual(result.sign.samples, 10)
        self.assertEqual(result.signatures_per_key, 3)


if __name__ == "__main__":
    unittest.main()
