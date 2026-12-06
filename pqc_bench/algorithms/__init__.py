"""Registry of benchmarkable signature schemes.

To add an algorithm, append one entry to ``_FACTORIES`` (and optionally a group).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from cryptography.hazmat.primitives.asymmetric import ec

from .base import KeyPair, SignatureScheme, UnsupportedAlgorithmError
from .ecdsa import EcdsaScheme, Secp256k1Scheme
from .oqs_scheme import OqsScheme, Variant
from .oqs_stateful import StatefulOqsScheme

_ROUND3 = "Round-3 submission"
_FALCON = "Round-3 Falcon (FIPS 206 FN-DSA pending)"
_ONRAMP = "NIST additional signatures, Round 3 candidate"
_SP800_208 = "NIST SP 800-208 (stateful, approved)"
_LATTICE_NTRU, _MULTIVARIATE, _HASH = "Lattice (NTRU)", "Multivariate", "Hash-based"


def _oqs(mech: str, name: str, status: str, family: str, level: int) -> Callable[[], SignatureScheme]:
    return lambda: OqsScheme([Variant(mech, name, status)], family=family, nist_level=level)


def _slh(fips: str, round3: str, suffix: str) -> Callable[[], SignatureScheme]:
    return lambda: OqsScheme(
        [Variant(fips, f"SLH-DSA-SHA2-{suffix}", "FIPS 205"),
         Variant(round3, f"SPHINCS+-SHA2-{suffix}", f"{_ROUND3} (pre-FIPS 205)")],
        family=_HASH, nist_level=1,
    )


_FACTORIES: dict[str, Callable[[], SignatureScheme]] = {
    # Classical baselines
    "ecdsa-secp256k1": lambda: Secp256k1Scheme("ECDSA-secp256k1"),  # libsecp256k1, as in Bitcoin Core
    "ecdsa-secp256k1-openssl": lambda: EcdsaScheme("ECDSA-secp256k1-OpenSSL", ec.SECP256K1()),
    "ecdsa-p256": lambda: EcdsaScheme("ECDSA-P256", ec.SECP256R1()),
    # Standardised / to-be-standardised PQC
    "ml-dsa-44": lambda: OqsScheme([Variant("ML-DSA-44", "ML-DSA-44", "FIPS 204")],
                                   family="Lattice (Module-LWE)", nist_level=2),
    "falcon-512": _oqs("Falcon-512", "Falcon-512", _FALCON, _LATTICE_NTRU, 1),
    "falcon-padded-512": _oqs("Falcon-padded-512", "Falcon-padded-512", _FALCON, _LATTICE_NTRU, 1),
    "sphincs-128f": _slh("SLH_DSA_PURE_SHA2_128F", "SPHINCS+-SHA2-128f-simple", "128f"),
    "sphincs-128s": _slh("SLH_DSA_PURE_SHA2_128S", "SPHINCS+-SHA2-128s-simple", "128s"),
    # NIST additional-signature on-ramp (small signatures, larger public keys)
    "mayo-1": _oqs("MAYO-1", "MAYO-1", _ONRAMP, _MULTIVARIATE, 1),
    "mayo-2": _oqs("MAYO-2", "MAYO-2", _ONRAMP, _MULTIVARIATE, 1),
    "snova-24-5-4": _oqs("SNOVA_24_5_4", "SNOVA-24-5-4", _ONRAMP, _MULTIVARIATE, 1),
    "uov-ip-pkc": _oqs("OV-Ip-pkc", "UOV-Ip-pkc", _ONRAMP, _MULTIVARIATE, 1),
    # Stateful hash-based (bounded signatures per key; SP 800-208 assigns no NIST category)
    "xmss-sha2-10-192": lambda: StatefulOqsScheme("XMSS-SHA2_10_192", "XMSS-SHA2_10_192", _SP800_208, _HASH + " (stateful)", None),
    "xmss-sha2-10-256": lambda: StatefulOqsScheme("XMSS-SHA2_10_256", "XMSS-SHA2_10_256", _SP800_208, _HASH + " (stateful)", None),
}

GROUPS: dict[str, tuple[str, ...]] = {
    # The four schemes of the original study (ECDSA now on the blockchain curve).
    "core": ("ecdsa-secp256k1", "ml-dsa-44", "falcon-512", "sphincs-128f"),
    "all": tuple(k for k in _FACTORIES if k not in ("ecdsa-p256", "ecdsa-secp256k1-openssl")),
    "stateful": ("xmss-sha2-10-192", "xmss-sha2-10-256"),
    "classical": ("ecdsa-secp256k1", "ecdsa-secp256k1-openssl", "ecdsa-p256"),
}
DEFAULT_ALGORITHMS: tuple[str, ...] = GROUPS["all"]


def available_keys() -> list[str]:
    return list(_FACTORIES)


def expand(selection: Iterable[str]) -> list[str]:
    """Resolve keys and group names into a de-duplicated, ordered key list."""
    out: list[str] = []
    for item in selection:
        item = item.lower()
        keys = GROUPS.get(item) or (item,)
        for k in keys:
            if k not in _FACTORIES:
                raise KeyError(f"Unknown algorithm {k!r}; choose from {available_keys()} or groups {list(GROUPS)}")
            if k not in out:
                out.append(k)
    return out


def create(key: str) -> SignatureScheme:
    """Instantiate the scheme registered under ``key`` (case-insensitive)."""
    try:
        return _FACTORIES[key.lower()]()
    except KeyError:
        raise KeyError(f"Unknown algorithm {key!r}; choose from {available_keys()}") from None


__all__ = [
    "DEFAULT_ALGORITHMS",
    "GROUPS",
    "KeyPair",
    "SignatureScheme",
    "UnsupportedAlgorithmError",
    "available_keys",
    "create",
    "expand",
]
