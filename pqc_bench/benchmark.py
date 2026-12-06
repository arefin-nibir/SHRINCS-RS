"""Timing harness: measures keygen / sign / verify for a SignatureScheme.

Methodology
-----------
* Key generation: ``warmup + trials`` independent key pairs. Native context
  allocation is done in the untimed ``scheme.prepare()`` hook.
* Signing: one key pair signs the message ``warmup + trials`` times.
* Verification: every signature produced in the timed signing phase is
  verified once (warm-up verifications reuse the first one). Every result must
  be ``True`` or the run aborts.
* A correctness self-test (valid signature accepted, tampered message
  rejected) runs before timing.
* The garbage collector is paused while timing, as ``timeit`` does.
"""

from __future__ import annotations

import gc
import statistics
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter_ns

from .algorithms import KeyPair, SignatureScheme
from .config import BenchmarkConfig
from .stats import TimingStats


class BenchmarkError(RuntimeError):
    """A scheme failed its correctness checks."""


@dataclass(frozen=True)
class BenchmarkResult:
    algorithm: str
    family: str
    nist_level: int | None
    status: str
    implementation: str
    keygen: TimingStats
    sign: TimingStats
    verify: TimingStats
    signature_size_mean: float
    signature_size_max: int
    public_key_size: int
    secret_key_size: int
    recoverable_signature_size: int | None
    quantum_safe: bool
    signatures_per_key: int | None  # stateful capacity; None = unlimited

    def to_row(self) -> dict[str, object]:
        return {
            "algorithm": self.algorithm,
            "family": self.family,
            "nist_level": "" if self.nist_level is None else self.nist_level,
            "status": self.status,
            "trials": self.sign.samples,
            **self.keygen.as_dict("keygen"),
            **self.sign.as_dict("sign"),
            **self.verify.as_dict("verify"),
            "signature_size_mean": round(self.signature_size_mean, 2),
            "signature_size_max": self.signature_size_max,
            "public_key_size": self.public_key_size,
            "secret_key_size": self.secret_key_size,
            "recoverable_signature_size": self.recoverable_signature_size or "",
            "quantum_safe": self.quantum_safe,
            "signatures_per_key": self.signatures_per_key or "",
            "implementation": self.implementation,
        }


@contextmanager
def _gc_paused() -> Iterator[None]:
    was_enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def self_test(scheme: SignatureScheme, message: bytes) -> None:
    """Check the scheme accepts a valid signature and rejects a forgery."""
    keypair = scheme.generate_keypair()
    try:
        signature = scheme.sign(keypair, message)
        if not scheme.verify(keypair, message, signature):
            raise BenchmarkError(f"{scheme.name}: valid signature was rejected")
        if scheme.verify(keypair, message + b"!", signature):
            raise BenchmarkError(f"{scheme.name}: signature over a tampered message was accepted")
    finally:
        scheme.release(keypair)


def _bench_keygen(scheme: SignatureScheme, cfg: BenchmarkConfig) -> list[int]:
    samples: list[int] = []
    for i in range(cfg.warmup + cfg.trials):
        scheme.prepare()
        start = perf_counter_ns()
        keypair = scheme.generate_keypair()
        elapsed = perf_counter_ns() - start
        scheme.release(keypair)
        if i >= cfg.warmup:
            samples.append(elapsed)
    return samples


def _time(op: Callable[[], object]) -> tuple[int, object]:
    start = perf_counter_ns()
    out = op()
    return perf_counter_ns() - start, out


def run_benchmark(scheme: SignatureScheme, cfg: BenchmarkConfig) -> BenchmarkResult:
    msg = cfg.message
    self_test(scheme, msg)

    with _gc_paused():
        keygen_ns = _bench_keygen(scheme, cfg)

        scheme.prepare()
        keypairs = [scheme.generate_keypair()]
        try:
            sign_ns: list[int] = []
            signed: list[tuple[KeyPair, bytes]] = []  # each signature with the key that made it
            used = 0
            for i in range(cfg.warmup + cfg.trials):
                cap = scheme.max_signatures_per_key
                if cap is not None and used == cap:  # stateful key exhausted: rotate (untimed)
                    scheme.prepare()
                    keypairs.append(scheme.generate_keypair())
                    used = 0
                kp = keypairs[-1]
                elapsed, sig = _time(lambda: scheme.sign(kp, msg))
                used += 1
                if i >= cfg.warmup:
                    sign_ns.append(elapsed)
                    signed.append((kp, sig))  # type: ignore[arg-type]

            verify_ns: list[int] = []
            queue = [signed[0]] * cfg.warmup + signed
            for i, (kp, sig) in enumerate(queue):
                elapsed, ok = _time(lambda: scheme.verify(kp, msg, sig))
                if not ok:
                    raise BenchmarkError(f"{scheme.name}: verification failed during timing")
                if i >= cfg.warmup:
                    verify_ns.append(elapsed)

            sizes = [len(s) for _, s in signed]
            public_key_size = len(keypairs[0].public_key)
            secret_key_size = keypairs[0].secret_key_size
        finally:
            for kp in keypairs:
                scheme.release(kp)

    return BenchmarkResult(
        algorithm=scheme.name,
        family=scheme.family,
        nist_level=scheme.nist_level,
        status=scheme.status,
        implementation=scheme.describe(),
        keygen=TimingStats.from_ns(keygen_ns),
        sign=TimingStats.from_ns(sign_ns),
        verify=TimingStats.from_ns(verify_ns),
        signature_size_mean=statistics.fmean(sizes),
        signature_size_max=max(sizes),
        public_key_size=public_key_size,
        secret_key_size=secret_key_size,
        recoverable_signature_size=scheme.recoverable_signature_size,
        quantum_safe=scheme.quantum_safe,
        signatures_per_key=scheme.max_signatures_per_key,
    )
