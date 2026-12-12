import json
import tempfile
import unittest
from pathlib import Path

from pqc_bench import algorithms
from pqc_bench.algorithms import UnsupportedAlgorithmError
from pqc_bench.benchmark import run_benchmark
from pqc_bench.cli import main
from pqc_bench.config import BenchmarkConfig
from pqc_bench.stats import TimingStats
from pqc_bench.storage import read_rows

try:
    import coincurve  # noqa: F401  (optional: ECDSA/Schnorr baselines)
    HAVE_COINCURVE = True
except ImportError:
    HAVE_COINCURVE = False


class StatsTest(unittest.TestCase):
    def test_from_ns(self):
        s = TimingStats.from_ns([1_000, 2_000, 3_000, 4_000])
        self.assertEqual((s.mean_us, s.median_us, s.min_us, s.max_us), (2.5, 2.5, 1.0, 4.0))
        self.assertEqual(s.samples, 4)

    def test_single_sample(self):
        s = TimingStats.from_ns([5_000])
        self.assertEqual((s.stdev_us, s.p95_us), (0.0, 5.0))


class BenchmarkTest(unittest.TestCase):
    @unittest.skipUnless(HAVE_COINCURVE, "coincurve not installed")
    def test_ecdsa_result_shape(self):
        result = run_benchmark(algorithms.create("ecdsa-secp256k1"), BenchmarkConfig(trials=5, warmup=1))
        self.assertEqual(result.sign.samples, 5)
        self.assertEqual(result.public_key_size, 33)
        self.assertTrue(68 <= result.signature_size_mean <= 72)  # DER-encoded
        self.assertEqual(result.recoverable_signature_size, 65)
        self.assertGreater(result.verify.mean_us, 0)


def _pq_available(key: str) -> bool:
    try:
        algorithms.create(key).variant  # resolves the liboqs mechanism
        return True
    except UnsupportedAlgorithmError:
        return False


class CliEndToEndTest(unittest.TestCase):
    def _run(self, tmp: str, *algs: str, extra: tuple[str, ...] = ()) -> Path:
        rc = main(["all", "--out", tmp, "--trials", "3", "--warmup", "0", "-a", *algs,
                   "--migrate-outputs", "1000000", *extra])
        self.assertEqual(rc, 0)
        return Path(tmp)

    @unittest.skipUnless(HAVE_COINCURVE, "coincurve not installed")
    def test_classical_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self._run(tmp, "ecdsa-secp256k1")
            rows = read_rows(out / "model_capacity.csv")
            naive = next(r for r in rows if r["scenario"] == "naive")
            self.assertEqual(naive["relative_tps"], "1.0")
            self.assertFalse((out / "model_crossover.csv").exists())  # no PQ scheme
            self.assertTrue((out / "model_migration.csv").exists())
            self.assertIn("benchmark_config", json.loads((out / "environment.json").read_text()))

    @unittest.skipUnless(_pq_available("mayo-2"), "liboqs with MAYO-2 not available")
    def test_with_pq_scheme(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self._run(tmp, "ecdsa-secp256k1", "mayo-2", "falcon-512",
                            extra=("--new-key-fraction", "0.05", "--state-weight", "0", "1"))
            self.assertTrue((out / "model_crossover.csv").exists())
            self.assertEqual(len(list((out / "charts").glob("*.png"))), 5)
            registry = [r for r in read_rows(out / "model_capacity.csv") if r["scenario"] == "account-registry"]
            self.assertEqual({r["new_key_fraction"] for r in registry}, {"0.05"})


if __name__ == "__main__":
    unittest.main()
