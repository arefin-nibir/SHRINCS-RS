"""Ethereum trace collector via a public JSON-RPC endpoint.

* new-key fraction: share of transactions with ``nonce == 0``. This is exact for
  each transaction, with no history needed (first transaction of an EOA).
* reuse: transactions per sender within the sampled window (truncated reuse).
* non-auth bytes: calldata + an assumed ~45 B envelope. The block JSON does not
  give raw transaction sizes. The same assumption appears in docs/TRACES.md and
  must be stated.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from ..stats import RunningStats
from .common import KeyCounter, checkpoint_plan, summary_row, write_outputs
from .http import json_rpc

DEFAULT_RPC = "https://ethereum-rpc.publicnode.com"
ENVELOPE_BYTES = 45  # assumed non-signature RLP envelope (nonce, gas, to, value, ...)


def calldata_bytes(input_hex: str) -> int:
    return max(0, (len(input_hex) - 2) // 2)


def collect(n_blocks: int, out_dir: Path, rpc: str = DEFAULT_RPC, end_block: int | None = None,
            checkpoints: Sequence[int] = (), log=print) -> list[Path]:
    """Sample ``n_blocks`` blocks ending at ``end_block``, walking backwards (see bitcoin.collect)."""
    end = end_block if end_block is not None else int(json_rpc(rpc, "eth_blockNumber", []), 16) - 64  # finalised
    marks = checkpoint_plan(n_blocks, checkpoints)
    keys = KeyCounter()
    sigs, nonauth = RunningStats(), RunningStats()
    new = 0
    files: list[Path] = []
    for done, number in enumerate(range(end, end - n_blocks, -1), start=1):
        block = json_rpc(rpc, "eth_getBlockByNumber", [hex(number), True])
        txs = block["transactions"]
        for tx in txs:
            sigs.add(1)
            nonauth.add(ENVELOPE_BYTES + calldata_bytes(tx["input"]))
            new += int(tx["nonce"], 16) == 0
            keys.add(tx["from"].lower())
        log(f"  block {number} ({len(txs):,} txs) - senders so far {len(keys):,}", file=sys.stderr)

        if done in marks:
            if nonauth.n == 0:
                raise ValueError("no transactions in the sampled blocks")
            files += write_outputs(
                marks[done](out_dir), "eth", summary_row(f"eth-{number}-{end}", sigs, nonauth, new / nonauth.n),
                keys, {
                    "chain": "ethereum", "rpc": rpc, "blocks": [number, end], "block_count": done,
                    "transactions": nonauth.n, "nonce_zero_transactions": new,
                    "notes": f"non-auth bytes = calldata + {ENVELOPE_BYTES} B assumed envelope; "
                             "reuse truncated to window",
                })
    return files
