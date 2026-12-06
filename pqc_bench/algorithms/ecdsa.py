"""Classical ECDSA baselines.

Two backends:

* :class:`Secp256k1Scheme` - libsecp256k1 (via ``coincurve``), the library
  Bitcoin Core uses. This is the realistic blockchain baseline.
* :class:`EcdsaScheme` - OpenSSL (via ``cryptography``). Fine for NIST curves,
  but OpenSSL has no optimised secp256k1 code (~10x slower), so it must not be
  used as the blockchain speed baseline.

Both sign SHA-256 digests with DER-encoded signatures and measure public keys
in SEC1 compressed form (33 B), as Bitcoin puts them on the wire.
"""

from __future__ import annotations

from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .base import KeyPair, SignatureScheme, UnsupportedAlgorithmError


class _EcdsaBase(SignatureScheme):
    family = "Classical (ECC)"
    nist_level = None  # broken by Shor's algorithm
    status = "Classical (quantum-vulnerable)"
    quantum_safe = False
    recoverable_signature_size = 65  # r || s || v, as used by Ethereum's ecrecover


class Secp256k1Scheme(_EcdsaBase):
    """ECDSA over secp256k1 using libsecp256k1 (constant-time, Bitcoin Core's library)."""

    def __init__(self, name: str = "ECDSA-secp256k1"):
        self.name = name

    @staticmethod
    def _lib() -> Any:
        try:
            import coincurve
        except ImportError as exc:
            raise UnsupportedAlgorithmError("coincurve (libsecp256k1) is not installed: pip install coincurve") from exc
        return coincurve

    def generate_keypair(self) -> KeyPair:
        private_key = self._lib().PrivateKey()
        public_key = private_key.public_key
        return KeyPair(public_key.format(compressed=True), 32, (private_key, public_key))

    def sign(self, keypair: KeyPair, message: bytes) -> bytes:
        private_key, _ = keypair.handle
        return private_key.sign(message)  # SHA-256, DER, low-S normalised

    def verify(self, keypair: KeyPair, message: bytes, signature: bytes) -> bool:
        _, public_key = keypair.handle
        try:
            return bool(public_key.verify(signature, message))
        except ValueError:  # malformed signature encoding
            return False

    def describe(self) -> str:
        from importlib.metadata import version

        self._lib()
        return f"{self.name} (secp256k1, SHA-256) via libsecp256k1 / coincurve {version('coincurve')}"


class EcdsaScheme(_EcdsaBase):
    """ECDSA with SHA-256 through OpenSSL (pyca/cryptography)."""

    def __init__(self, name: str = "ECDSA-P256", curve: ec.EllipticCurve | None = None):
        self.name = name
        self._curve = curve or ec.SECP256R1()
        self._algorithm = ec.ECDSA(hashes.SHA256())

    def generate_keypair(self) -> KeyPair:
        private_key = ec.generate_private_key(self._curve)
        public_key = private_key.public_key()
        encoded = public_key.public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
        secret_size = (self._curve.key_size + 7) // 8
        return KeyPair(encoded, secret_size, (private_key, public_key))

    def sign(self, keypair: KeyPair, message: bytes) -> bytes:
        private_key, _ = keypair.handle
        return private_key.sign(message, self._algorithm)

    def verify(self, keypair: KeyPair, message: bytes, signature: bytes) -> bool:
        _, public_key = keypair.handle
        try:
            public_key.verify(signature, message, self._algorithm)
        except InvalidSignature:
            return False
        return True

    def describe(self) -> str:
        from cryptography import __version__

        return f"{self.name} ({self._curve.name}, SHA-256) via OpenSSL / cryptography {__version__}"
