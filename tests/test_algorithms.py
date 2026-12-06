import unittest

from pqc_bench import algorithms
from pqc_bench.algorithms import UnsupportedAlgorithmError

# Reference public-key sizes (bytes) from the respective specifications.
EXPECTED_PUBLIC_KEY = {
    "ecdsa-secp256k1": 33, "ecdsa-secp256k1-openssl": 33, "ecdsa-p256": 33,
    "ml-dsa-44": 1312,
    "falcon-512": 897, "falcon-padded-512": 897,
    "sphincs-128f": 32, "sphincs-128s": 32,
    "mayo-1": 1420, "mayo-2": 4912,
    "snova-24-5-4": 1016,
    "uov-ip-pkc": 43576,
    "xmss-sha2-10-192": 52, "xmss-sha2-10-256": 68,
}
MESSAGE = b"unit-test message"


class RegistryTest(unittest.TestCase):
    def test_registry_matches_expectations(self):
        self.assertEqual(set(algorithms.available_keys()), set(EXPECTED_PUBLIC_KEY))

    def test_core_group_is_original_four(self):
        self.assertEqual(algorithms.expand(["core"]),
                         ["ecdsa-secp256k1", "ml-dsa-44", "falcon-512", "sphincs-128f"])

    def test_expand_dedupes_and_rejects_unknown(self):
        self.assertEqual(algorithms.expand(["mayo-1", "MAYO-1"]), ["mayo-1"])
        with self.assertRaises(KeyError):
            algorithms.expand(["rsa"])

    def test_unknown_key(self):
        with self.assertRaises(KeyError):
            algorithms.create("rsa")


class EcdsaBackendTest(unittest.TestCase):
    def test_backends_interoperate(self):
        """A libsecp256k1 signature must verify under OpenSSL and vice versa (same curve, hash, DER)."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        lib = algorithms.create("ecdsa-secp256k1")
        try:
            kp = lib.generate_keypair()
        except UnsupportedAlgorithmError as exc:
            self.skipTest(str(exc))
        sig = lib.sign(kp, MESSAGE)
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), kp.public_key)
        pub.verify(sig, MESSAGE, ec.ECDSA(hashes.SHA256()))  # raises if invalid

        # OpenSSL emits high-S signatures ~50% of the time; libsecp256k1 (like Bitcoin's
        # BIP-62/146 low-S rule) accepts only the low-S form. Same signature, both forms:
        from coincurve import PublicKey
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature

        n = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141  # secp256k1 group order
        ossl = algorithms.create("ecdsa-secp256k1-openssl")
        okp = ossl.generate_keypair()
        r, s = decode_dss_signature(ossl.sign(okp, MESSAGE))
        low_s, high_s = min(s, n - s), max(s, n - s)
        verifier = PublicKey(okp.public_key)
        self.assertTrue(verifier.verify(encode_dss_signature(r, low_s), MESSAGE))
        self.assertFalse(verifier.verify(encode_dss_signature(r, high_s), MESSAGE))
        self.assertTrue(ossl.verify(okp, MESSAGE, encode_dss_signature(r, high_s)))  # OpenSSL accepts both


class SchemeContractTest(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        for key in algorithms.available_keys():
            with self.subTest(algorithm=key):
                scheme = algorithms.create(key)
                try:
                    scheme.prepare()
                    kp = scheme.generate_keypair()
                except UnsupportedAlgorithmError as exc:
                    self.skipTest(str(exc))
                try:
                    self.assertEqual(len(kp.public_key), EXPECTED_PUBLIC_KEY[key])
                    self.assertGreater(kp.secret_key_size, 0)
                    self.assertTrue(scheme.status)
                    sig = scheme.sign(kp, MESSAGE)
                    self.assertTrue(scheme.verify(kp, MESSAGE, sig))
                    self.assertFalse(scheme.verify(kp, MESSAGE + b"x", sig))
                    other = scheme.generate_keypair()
                    try:
                        self.assertFalse(scheme.verify(other, MESSAGE, sig))
                    finally:
                        scheme.release(other)
                finally:
                    scheme.release(kp)


if __name__ == "__main__":
    unittest.main()
