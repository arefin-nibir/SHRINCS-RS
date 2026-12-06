import sys
import tempfile
import unittest
from pathlib import Path

from pqc_bench.model import (
    CHAINS,
    LEDGERS,
    NAIVE,
    ChainParams,
    Scenario,
    SchemeProfile,
    Workload,
    account_workloads_from_trace,
    build_scenarios,
    estimate_migration,
    evaluate,
    footprint,
    lower_envelope,
    utxo_workloads_from_trace,
)
from pqc_bench.model.crossover import crossover

ECDSA = SchemeProfile("ECDSA", 71, 33, 60.0, recoverable_signature_size=65)
FALCON = SchemeProfile("Falcon", 655, 897, 45.0, nist_level=1)
SMALL_SIG = SchemeProfile("SmallSig", 100, 1000, 50.0, nist_level=1)
SMALL_PK = SchemeProfile("SmallPk", 600, 100, 50.0, nist_level=1)


def _write(tmp: str, name: str, text: str) -> Path:
    p = Path(tmp) / name
    p.write_text(text, encoding="utf-8")
    return p


class LedgerTest(unittest.TestCase):
    def test_naive_scenario_reproduces_original_study(self):
        scn = Scenario("naive", LEDGERS["utxo-plain"], CHAINS["legacy"], NAIVE)
        ecdsa, falcon = evaluate(scn, [ECDSA, FALCON], "ECDSA")
        self.assertEqual(ecdsa.tx_per_block, 3937)  # 1e6 // (150 + 71 + 33)
        self.assertEqual(falcon.tx_per_block, 587)  # 1e6 // (150 + 655 + 897)
        self.assertAlmostEqual(falcon.relative_tps, 587 / 3937)

    def test_segwit_discounts_auth_bytes_only(self):
        fp = footprint(FALCON, NAIVE, LEDGERS["utxo-segwit"])
        self.assertEqual(fp.history_bytes, 150 + 655 + 897)
        self.assertEqual(fp.capacity_units(LEDGERS["utxo-segwit"]), 150 + (655 + 897) / 4)

    def test_inputs_multiply_auth(self):
        w = Workload("w", "assumed", signatures_per_tx=2.5, nonauth_bytes_per_tx=100)
        fp = footprint(FALCON, w, LEDGERS["utxo-plain"])
        self.assertAlmostEqual(fp.auth_bytes, 2.5 * (655 + 897))

    def test_key_recovery_only_for_recoverable_schemes(self):
        ledger = LEDGERS["account-stateless"]
        self.assertEqual(footprint(ECDSA, NAIVE, ledger).auth_bytes, 65)
        self.assertTrue(footprint(ECDSA, NAIVE, ledger).key_recovered)
        self.assertEqual(footprint(FALCON, NAIVE, ledger).auth_bytes, 655 + 897)

    def test_registry_charges_key_once(self):
        w = NAIVE.with_new_key_fraction(0.25)
        fp = footprint(FALCON, w, LEDGERS["account-registry"])
        self.assertAlmostEqual(fp.pubkey_bytes, 0.25 * 897)
        self.assertAlmostEqual(fp.state_bytes, 0.25 * 897)
        self.assertEqual(footprint(ECDSA, w, LEDGERS["account-registry"]).state_bytes, 0)

    def test_verification_bound(self):
        chain = ChainParams("fast", block_capacity=1e9, block_interval_s=0.4, verify_cores=2)
        (r,) = evaluate(Scenario("s", LEDGERS["utxo-plain"], chain, NAIVE), [FALCON], "Falcon")
        self.assertEqual(r.binding, "verification")
        self.assertEqual(r.tx_per_block, int(0.4 * 1e6 * 2 / 45.0))

    def test_missing_baseline(self):
        scn = Scenario("naive", LEDGERS["utxo-plain"], CHAINS["legacy"], NAIVE)
        (r,) = evaluate(scn, [FALCON], "ECDSA")
        self.assertIsNone(r.relative_tps)


class CrossoverTest(unittest.TestCase):
    def test_closed_form(self):
        self.assertAlmostEqual(crossover(SMALL_SIG, SMALL_PK), 500 / 900)
        self.assertAlmostEqual(crossover(SMALL_SIG, SMALL_PK, state_weight=1.0), 500 / 1800)

    def test_envelope(self):
        segs = lower_envelope([SMALL_SIG, SMALL_PK, FALCON])
        self.assertEqual([s.algorithm for s in segs], ["SmallSig", "SmallPk"])
        self.assertAlmostEqual(segs[0].f_end, 500 / 900)
        self.assertEqual((segs[0].f_start, segs[-1].f_end), (0.0, 1.0))

    def test_single_winner(self):
        (seg,) = lower_envelope([FALCON, SchemeProfile("Big", 5000, 5000, 1.0, nist_level=1)])
        self.assertEqual(seg.algorithm, "Falcon")


class WorkloadTest(unittest.TestCase):
    def test_utxo_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _write(tmp, "u.csv", "input_count,total_bytes,auth_bytes\n1,250,108\n3,600,324\n")
            (w,) = utxo_workloads_from_trace(p)
            self.assertEqual(w.signatures_per_tx, 2.0)
            self.assertEqual(w.nonauth_bytes_per_tx, (142 + 276) / 2)
            self.assertEqual((w.sample_size, w.source), (2, "trace:u.csv"))

    def test_account_trace_nonce(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _write(tmp, "a.csv", "nonce,total_bytes,auth_bytes\n0,200,65\n5,180,65\n1,300,65\n0,100,65\n")
            self.assertEqual(account_workloads_from_trace(p)[0].new_key_fraction, 0.5)

    def test_account_trace_sender(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _write(tmp, "a.csv", "sender,total_bytes,auth_bytes\na,200,65\nb,200,65\na,200,65\na,200,65\n")
            self.assertEqual(account_workloads_from_trace(p)[0].new_key_fraction, 0.5)

    def test_bad_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _write(tmp, "u.csv", "input_count,total_bytes,auth_bytes\n1,50,108\n")
            with self.assertRaises(ValueError):
                utxo_workloads_from_trace(p)

    def test_summary_trace_gives_one_workload_per_period(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _write(tmp, "s.csv", "period,n_tx,signatures_per_tx,nonauth_mean,nonauth_sd,new_key_fraction\n"
                                     "2026-01,1000000,1,120,40,0.03\n2026-02,900000,1,125,41,0.025\n")
            months = account_workloads_from_trace(p)
            self.assertEqual([w.new_key_fraction for w in months], [0.03, 0.025])
            self.assertAlmostEqual(months[0].nonauth_ci95, 1.96 * 40 / 1000)
            names = [s.name for s in build_scenarios(account=months)]
            self.assertIn("account-registry[account:2026-02]", names)
            utxo = utxo_workloads_from_trace(p)
            self.assertEqual(utxo[0].new_key_fraction, 1.0)  # UTXO always reveals the key

    @unittest.skipIf(sys.platform == "win32", "resource module unavailable")
    def test_raw_trace_streams_in_constant_memory(self):
        import resource

        rows = 300_000
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "big.csv"
            with p.open("w") as f:
                f.write("nonce,total_bytes,auth_bytes\n")
                f.writelines(f"{i % 7},{200 + i % 50},65\n" for i in range(rows))
            before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            (w,) = account_workloads_from_trace(p)
            grown_mb = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / 1024
        self.assertEqual(w.sample_size, rows)
        self.assertAlmostEqual(w.new_key_fraction, len(range(0, rows, 7)) / rows)
        self.assertLess(grown_mb, 40)  # a list of 300k dict rows would need ~150 MB

    def test_validation(self):
        with self.assertRaises(ValueError):
            Workload("w", "assumed", 1, 100, new_key_fraction=1.5)


class MigrationTest(unittest.TestCase):
    def test_days(self):
        scn = Scenario("btc", LEDGERS["utxo-segwit"], CHAINS["bitcoin"], NAIVE)
        est = estimate_migration(scn, ECDSA, outputs=1_000_000, block_share=0.5)
        per_output = 150 + (71 + 33) / 4
        self.assertAlmostEqual(est.units_per_output, per_output)
        self.assertAlmostEqual(est.blocks, 1_000_000 * per_output / 500_000)
        self.assertAlmostEqual(est.days, est.blocks * 600 / 86_400)


if __name__ == "__main__":
    unittest.main()
