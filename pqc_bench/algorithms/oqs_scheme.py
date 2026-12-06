"""Post-quantum signature schemes provided by liboqs (liboqs-python)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .base import KeyPair, SignatureScheme, UnsupportedAlgorithmError


def _oqs() -> Any:
    # Imported lazily: importing ``oqs`` may try to locate/build liboqs, and the
    # ECDSA baseline should keep working on machines without it.
    try:
        import oqs
    except Exception as exc:  # ImportError, or liboqs load failure
        raise UnsupportedAlgorithmError(f"liboqs-python is not usable: {exc}") from exc
    return oqs


@dataclass(frozen=True)
class Variant:
    """One liboqs mechanism that can provide a scheme.

    Naming and standard status differ across liboqs releases (e.g. Round-3
    ``SPHINCS+-...`` vs FIPS 205 ``SLH_DSA_...``), so a scheme lists variants in
    order of preference and reports the name/status of the one actually used.
    """

    mechanism: str
    name: str
    status: str


class OqsScheme(SignatureScheme):
    """Adapter for any liboqs signature mechanism."""

    def __init__(self, variants: Sequence[Variant], family: str, nist_level: int):
        if not variants:
            raise ValueError("at least one variant is required")
        self.family = family
        self.nist_level = nist_level
        self._variants = tuple(variants)
        self._spare = None  # pre-allocated oqs.Signature for the next keygen

    @cached_property
    def variant(self) -> Variant:
        enabled = set(_oqs().get_enabled_sig_mechanisms())
        for v in self._variants:
            if v.mechanism in enabled:
                return v
        raise UnsupportedAlgorithmError(
            f"none of {[v.mechanism for v in self._variants]} is enabled in this liboqs build"
        )

    @property
    def mechanism(self) -> str:
        return self.variant.mechanism

    @property
    def name(self) -> str:  # type: ignore[override]
        try:
            return self.variant.name
        except UnsupportedAlgorithmError:
            return self._variants[0].name

    @property
    def status(self) -> str:  # type: ignore[override]
        return self.variant.status

    def prepare(self) -> None:
        if self._spare is None:
            self._spare = _oqs().Signature(self.mechanism)

    def generate_keypair(self) -> KeyPair:
        signer, self._spare = self._spare, None
        if signer is None:
            signer = _oqs().Signature(self.mechanism)
        public_key = signer.generate_keypair()
        return KeyPair(public_key, int(signer.length_secret_key), signer)

    def sign(self, keypair: KeyPair, message: bytes) -> bytes:
        return keypair.handle.sign(message)

    def verify(self, keypair: KeyPair, message: bytes, signature: bytes) -> bool:
        return keypair.handle.verify(message, signature, keypair.public_key)

    def release(self, keypair: KeyPair) -> None:
        keypair.handle.free()

    def describe(self) -> str:
        return f"{self.name} ({self.mechanism}, {self.status}) via liboqs {_oqs().oqs_version()}"
