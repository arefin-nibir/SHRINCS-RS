"""Preset ledgers, chains and the scenarios that combine them.

Values are tagged by origin: "protocol" = consensus constants; "assumed" =
modelling choices that should be stated (or replaced) in a paper.
"""

from __future__ import annotations

from collections.abc import Sequence

from .capacity import ChainParams, Scenario
from .ledger import LedgerModel, PubkeyPolicy
from .workload import NAIVE, Workload

LEDGERS: dict[str, LedgerModel] = {
    "utxo-plain": LedgerModel("UTXO, no witness discount", "utxo", PubkeyPolicy.REVEAL),
    "utxo-segwit": LedgerModel("UTXO + SegWit (witness /4)", "utxo", PubkeyPolicy.REVEAL, witness_discount=4.0),
    "account-stateless": LedgerModel("Account, key in every tx", "account", PubkeyPolicy.REVEAL, key_recovery=True),
    "account-registry": LedgerModel("Account, key registered once", "account", PubkeyPolicy.REGISTER, key_recovery=True),
}

CHAINS: dict[str, ChainParams] = {
    # Reproduces the original study: 1 MB raw bytes every 10 s.
    "legacy": ChainParams("1 MB / 10 s", 1_000_000, 10.0, source="assumed (original study)"),
    # 4,000,000 weight units = 1,000,000 vbytes; 600 s target spacing.
    "bitcoin": ChainParams("Bitcoin 4 MWU / 600 s", 1_000_000, 600.0, source="protocol"),
    # Generic byte-budgeted account chain. Ethereum is gas-, not byte-limited.
    "account": ChainParams("Account chain 1 MB / 12 s", 1_000_000, 12.0, source="assumed"),
}


def build_scenarios(utxo: Sequence[Workload] = (), account: Sequence[Workload] = ()) -> list[Scenario]:
    """Default scenario set: one scenario per (ledger, workload) pair.

    Workloads default to the assumed naive one. Pass several workloads (e.g.
    one per month from a summary trace) for a time-stability analysis.
    """
    utxo = list(utxo) or [NAIVE]
    account = list(account) or [NAIVE]

    def tag(base: str, w: Workload, many: bool) -> str:
        return f"{base}[{w.name}]" if many else base

    scenarios = [Scenario("naive", LEDGERS["utxo-plain"], CHAINS["legacy"], NAIVE)]
    scenarios += [Scenario(tag("bitcoin-segwit", w, len(utxo) > 1), LEDGERS["utxo-segwit"], CHAINS["bitcoin"], w)
                  for w in utxo]
    for ledger in ("account-stateless", "account-registry"):
        scenarios += [Scenario(tag(ledger, w, len(account) > 1), LEDGERS[ledger], CHAINS["account"], w)
                      for w in account]
    return scenarios
