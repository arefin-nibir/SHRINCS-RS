"""How a ledger design turns signatures and public keys into on-chain bytes.

Three mechanisms decide the cost of a signature scheme on a ledger, and they
are what make the best scheme depend on the ledger design:

1. Public-key placement (``PubkeyPolicy``):
   * REVEAL   - the key travels with every signature (Bitcoin P2WPKH/P2MR
                spends, stateless account chains).
   * REGISTER - the key is written on-chain once, the first time an account
                signs, and kept in state; later txs carry only the signature.
2. Key recovery - ECDSA lets the verifier recover the key from a 65-byte
   (r, s, v) signature, so Ethereum-style ledgers carry no key at all. No
   NIST PQ scheme supports this.
3. Witness discount - SegWit counts witness bytes (signatures/keys) at 1/4
   weight toward the block limit, but they are still stored in full.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .schemes import SchemeProfile
from .workload import Workload


class PubkeyPolicy(str, Enum):
    REVEAL = "reveal"
    REGISTER = "register"


@dataclass(frozen=True)
class LedgerModel:
    name: str
    kind: str  # "utxo" | "account" (descriptive)
    pubkey_policy: PubkeyPolicy
    witness_discount: float = 1.0  # auth bytes count 1/discount toward the block limit
    key_recovery: bool = False  # ledger accepts key-recovering signatures
    auth_overhead_bytes: float = 0.0  # per-signature framing (length prefixes, script)

    def __post_init__(self) -> None:
        if self.witness_discount < 1:
            raise ValueError("witness_discount must be >= 1")


@dataclass(frozen=True)
class TxFootprint:
    signatures: float
    signature_bytes: float  # per tx, all signatures
    pubkey_bytes: float  # per tx, public keys written to history
    nonauth_bytes: float
    state_bytes: float  # per tx, public keys added to the key registry (state)
    key_recovered: bool

    @property
    def auth_bytes(self) -> float:
        return self.signature_bytes + self.pubkey_bytes

    @property
    def history_bytes(self) -> float:
        """Bytes stored in the block history (what archival nodes keep)."""
        return self.nonauth_bytes + self.auth_bytes

    def capacity_units(self, ledger: LedgerModel) -> float:
        """Bytes counted toward the block limit (vbytes under SegWit)."""
        return self.nonauth_bytes + self.auth_bytes / ledger.witness_discount


def footprint(scheme: SchemeProfile, workload: Workload, ledger: LedgerModel) -> TxFootprint:
    n = workload.signatures_per_tx
    recovered = ledger.key_recovery and scheme.key_recoverable
    if recovered:
        sig = float(scheme.recoverable_signature_size)  # type: ignore[arg-type]
        pk_history = pk_state = 0.0
    else:
        sig = scheme.signature_size
        if ledger.pubkey_policy is PubkeyPolicy.REVEAL:
            pk_history, pk_state = float(scheme.public_key_size), 0.0
        else:
            share = workload.new_key_fraction
            pk_history = pk_state = share * scheme.public_key_size
    return TxFootprint(
        signatures=n,
        signature_bytes=n * (sig + ledger.auth_overhead_bytes),
        pubkey_bytes=n * pk_history,
        nonauth_bytes=workload.nonauth_bytes_per_tx,
        state_bytes=n * pk_state,
        key_recovered=recovered,
    )
