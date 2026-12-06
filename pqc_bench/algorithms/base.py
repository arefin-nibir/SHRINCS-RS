"""Common interface every benchmarked signature scheme implements.

The benchmark runner only talks to :class:`SignatureScheme`, so adding a new
algorithm means writing one adapter class and registering it in
``pqc_bench.algorithms`` — nothing else in the project needs to change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class UnsupportedAlgorithmError(RuntimeError):
    """Raised when the underlying crypto library cannot provide a scheme."""


@dataclass
class KeyPair:
    """A generated key pair.

    ``public_key`` is the wire encoding that would be stored on-chain.
    ``handle`` is a scheme-private object (e.g. a library key object) that
    holds the secret key; only the scheme that created it may use it.
    """

    public_key: bytes
    secret_key_size: int
    handle: Any = field(repr=False)


class SignatureScheme(ABC):
    """Adapter around one digital-signature algorithm."""

    #: Human-readable label used in result files and charts.
    name: str
    #: Algorithm family, e.g. "Lattice" or "Hash-based".
    family: str
    #: Claimed NIST post-quantum security category (None = not quantum-safe).
    nist_level: int | None
    #: Standardisation status of the *implementation measured*, e.g. "FIPS 204".
    status: str = "unspecified"
    #: Size of a signature from which the public key can be recovered
    #: (ECDSA r,s,v = 65 B). None = key recovery not supported.
    recoverable_signature_size: int | None = None
    #: False only for classical (Shor-breakable) schemes.
    quantum_safe: bool = True
    #: Stateful schemes (XMSS/LMS) can sign only this many times per key; None = unlimited.
    #: Valid after the first ``generate_keypair`` call.
    max_signatures_per_key: int | None = None

    @property
    def stateful(self) -> bool:
        return self.max_signatures_per_key is not None

    def prepare(self) -> None:
        """Untimed setup run before each timed key generation.

        Override to allocate native contexts so their cost does not pollute
        the key-generation measurement.
        """

    @abstractmethod
    def generate_keypair(self) -> KeyPair:
        """Generate a fresh key pair (this call is timed)."""

    @abstractmethod
    def sign(self, keypair: KeyPair, message: bytes) -> bytes:
        """Sign ``message`` with ``keypair``'s secret key (timed)."""

    @abstractmethod
    def verify(self, keypair: KeyPair, message: bytes, signature: bytes) -> bool:
        """Return True iff ``signature`` is valid for ``message`` (timed)."""

    def release(self, keypair: KeyPair) -> None:
        """Free any native resources held by ``keypair`` (untimed)."""

    def describe(self) -> str:
        """Implementation details for logs/metadata."""
        return self.name

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.name!r})"
