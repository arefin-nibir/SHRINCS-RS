"""Stateful hash-based signatures (XMSS, NIST SP 800-208) via liboqs.

Each key can produce a bounded number of signatures, and the signer must never
reuse a one-time leaf. liboqs advances and persists the leaf index inside
``sign``. Its key-update callback is part of the measured signing cost, as it
would be in a real wallet.

Note: in liboqs 0.14, LMS is verify-only, so LMS cannot be benchmarked here.
Its sizes enter the ledger model as spec profiles instead
(``pqc_bench.model.reuse``).
"""

from __future__ import annotations

from .base import KeyPair, SignatureScheme, UnsupportedAlgorithmError
from .oqs_scheme import _oqs


class StatefulOqsScheme(SignatureScheme):
    def __init__(self, mechanism: str, name: str, status: str, family: str, nist_level: int | None):
        self.name = name
        self.status = status
        self.family = family
        self.nist_level = nist_level
        self._mechanism = mechanism
        self._spare = None

    def _new_signer(self):
        oqs = _oqs()
        if self._mechanism not in oqs.get_enabled_stateful_sig_mechanisms():
            raise UnsupportedAlgorithmError(f"{self._mechanism} is not enabled in this liboqs build")
        return oqs.StatefulSignature(self._mechanism)

    def prepare(self) -> None:
        if self._spare is None:
            self._spare = self._new_signer()

    def generate_keypair(self) -> KeyPair:
        signer, self._spare = self._spare, None
        signer = signer or self._new_signer()
        public_key = signer.generate_keypair()
        if self.max_signatures_per_key is None:
            self.max_signatures_per_key = int(signer.sigs_total())
        return KeyPair(public_key, int(signer.length_secret_key), signer)

    def sign(self, keypair: KeyPair, message: bytes) -> bytes:
        return keypair.handle.sign(message)  # advances the one-time leaf index

    def verify(self, keypair: KeyPair, message: bytes, signature: bytes) -> bool:
        return keypair.handle.verify(message, signature, keypair.public_key)

    def release(self, keypair: KeyPair) -> None:
        keypair.handle.free()

    def describe(self) -> str:
        self._new_signer().free()  # raises if unsupported
        return f"{self.name} ({self._mechanism}, {self.status}) via liboqs {_oqs().oqs_version()}"
