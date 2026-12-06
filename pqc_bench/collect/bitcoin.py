"""Bitcoin trace collector: parses raw blocks from an Esplora REST API.

Why raw blocks: a single request returns every transaction, and spending
inputs carry the spender's **public key** in the witness (P2WPKH, also nested
in P2SH) or the scriptSig (P2PKH). Reuse can therefore be counted **per key**,
exactly, with no prevout lookups. Taproot key-path spends and script spends do
not reveal a key this way. They are counted as *unidentified*, and their share
is reported as a coverage figure.

Correctness check: every block's header hash and merkle root (over recomputed
txids) are verified locally, so each block needs exactly one API request.

Workload sample (matches docs/TRACES.md): non-coinbase transactions whose
inputs are *all* native P2WPKH. For those, auth bytes are measured exactly as
the serialised witness bytes (no 108-byte approximation needed).
"""

from __future__ import annotations

import hashlib
import pickle
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..stats import RunningStats
from .common import KeyCounter, checkpoint_plan, summary_row, write_outputs
from .http import get_bytes, get_text

DEFAULT_API = "https://blockstream.info/api"  # any Esplora instance works


# ------------------------------------------------------------------ parsing

class _Reader:
    __slots__ = ("buf", "pos")

    def __init__(self, buf: bytes, pos: int = 0):
        self.buf, self.pos = buf, pos

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.buf):
            raise ValueError("truncated block data")
        out = self.buf[self.pos:self.pos + n]
        self.pos += n
        return out

    def varint(self) -> int:
        first = self.take(1)[0]
        if first < 0xFD:
            return first
        return int.from_bytes(self.take({0xFD: 2, 0xFE: 4, 0xFF: 8}[first]), "little")


@dataclass
class TxInfo:
    txid: str
    size: int
    coinbase: bool
    n_inputs: int
    pubkeys: list[bytes] = field(default_factory=list)  # one per input whose key is visible
    all_native_p2wpkh: bool = False
    auth_bytes: int = 0  # witness bytes of the native P2WPKH inputs
    wtxid: str = ""  # hash of the full serialisation incl. witness (BIP-141)
    segwit: bool = False
    coinbase_scripts: list[bytes] = field(default_factory=list)  # coinbase only
    coinbase_witness: list[bytes] = field(default_factory=list)  # coinbase only: [witness reserved value]


def _is_pubkey(b: bytes) -> bool:
    return (len(b) == 33 and b[0] in (2, 3)) or (len(b) == 65 and b[0] == 4)


def _is_sig(b: bytes) -> bool:
    return 9 <= len(b) <= 73 and b[0] == 0x30  # DER sequence + sighash byte


def _script_pushes(script: bytes) -> list[bytes] | None:
    """Direct pushes only (opcodes 0x01-0x4b); None if the script has anything else."""
    out, i = [], 0
    while i < len(script):
        op = script[i]
        if not 1 <= op <= 75 or i + 1 + op > len(script):
            return None
        out.append(script[i + 1:i + 1 + op])
        i += 1 + op
    return out


def _dsha(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def parse_tx(r: _Reader) -> TxInfo:
    start = r.pos
    r.take(4)  # version
    segwit = r.buf[r.pos] == 0 and r.buf[r.pos + 1] != 0
    if segwit:
        r.take(2)
    body_start = r.pos
    n_in = r.varint()
    script_sigs, coinbase = [], False
    for _ in range(n_in):
        prev = r.take(36)
        coinbase = coinbase or prev[:32] == b"\x00" * 32
        script_sigs.append(r.take(r.varint()))
        r.take(4)  # sequence
    out_scripts = []
    for _ in range(r.varint()):
        r.take(8)
        script = r.take(r.varint())
        if coinbase:  # only the coinbase's outputs matter (witness commitment)
            out_scripts.append(script)
    body_end = r.pos
    witnesses: list[tuple[list[bytes], int]] = []
    if segwit:
        for _ in range(n_in):
            w_start = r.pos
            items = [r.take(r.varint()) for _ in range(r.varint())]
            witnesses.append((items, r.pos - w_start))
    r.take(4)  # locktime
    end = r.pos

    raw = r.buf
    stripped = raw[start:start + 4] + raw[body_start:body_end] + raw[end - 4:end]
    info = TxInfo(txid=_dsha(stripped)[::-1].hex(), size=end - start, coinbase=coinbase, n_inputs=n_in,
                  wtxid=_dsha(raw[start:end])[::-1].hex(), segwit=segwit)
    if coinbase:
        info.coinbase_scripts = out_scripts
        info.coinbase_witness = witnesses[0][0] if segwit else []
        return info

    native = 0
    for i in range(n_in):
        items, w_len = witnesses[i] if segwit else ([], 0)
        p2wpkh = len(items) == 2 and _is_sig(items[0]) and _is_pubkey(items[1]) and len(items[1]) == 33
        if p2wpkh:
            info.pubkeys.append(items[1])
            if not script_sigs[i]:  # native (not nested in P2SH)
                native += 1
                info.auth_bytes += w_len
            continue
        pushes = _script_pushes(script_sigs[i]) if not items else None
        if pushes and len(pushes) == 2 and _is_sig(pushes[0]) and _is_pubkey(pushes[1]):  # legacy P2PKH
            info.pubkeys.append(pushes[1])
    info.all_native_p2wpkh = native == n_in
    return info


def block_header_fields(raw: bytes) -> tuple[str, str, bytes]:
    """(block hash, previous block hash, merkle root) from the 80-byte header."""
    if len(raw) < 80:
        raise ValueError("block shorter than its header")
    return _dsha(raw[:80])[::-1].hex(), raw[4:36][::-1].hex(), raw[36:68]


def merkle_root(txids_hex: Sequence[str]) -> bytes:
    """Bitcoin merkle root over txids (given in display order, i.e. reversed hex)."""
    level = [bytes.fromhex(t)[::-1] for t in txids_hex]
    if not level:
        raise ValueError("block without transactions")
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [_dsha(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def parse_block(raw: bytes, expected_hash: str | None = None) -> list[TxInfo]:
    """Parse and verify a raw block: header hash (if given) and merkle root over all txids.

    Verifying the merkle root proves every parsed transaction is byte-exact,
    with no extra API request.
    """
    block_hash, _, root = block_header_fields(raw)
    if expected_hash is not None and block_hash != expected_hash:
        raise ValueError(f"block hash mismatch: expected {expected_hash}, header hashes to {block_hash}")
    r = _Reader(raw, 80)
    txs = [parse_tx(r) for _ in range(r.varint())]
    if r.pos != len(raw):
        raise ValueError(f"block has {len(raw) - r.pos} trailing bytes")
    if merkle_root([t.txid for t in txs]) != root:
        raise ValueError(f"merkle root mismatch in block {block_hash}: parser bug or corrupted data")
    _verify_witness_commitment(txs, block_hash)
    return txs


WITNESS_COMMITMENT_PREFIX = bytes.fromhex("6a24aa21a9ed")  # OP_RETURN, push 36, BIP-141 header


def _verify_witness_commitment(txs: Sequence[TxInfo], block_hash: str) -> None:
    """BIP-141: the merkle root does not cover witnesses; the coinbase commits to them.

    The pubkeys and auth bytes this tool measures live in witnesses, so they
    are verified here: commitment = SHA256d(witness merkle root || reserved value).
    """
    if not any(t.segwit for t in txs[1:]):
        return
    coinbase = txs[0]
    candidates = [s for s in coinbase.coinbase_scripts
                  if len(s) >= 38 and s.startswith(WITNESS_COMMITMENT_PREFIX)]
    if not candidates or len(coinbase.coinbase_witness) != 1:
        raise ValueError(f"block {block_hash} has witness data but no valid witness commitment")
    witness_root = merkle_root(["00" * 32] + [t.wtxid for t in txs[1:]])  # coinbase wtxid is zero
    if _dsha(witness_root + coinbase.coinbase_witness[0]) != candidates[-1][6:38]:
        raise ValueError(f"witness commitment mismatch in block {block_hash}: parser bug or corrupted data")


# --------------------------------------------------------------- collection

@dataclass
class _State:
    """Everything needed to resume a collection after an interruption."""

    end: int
    n_blocks: int
    done: int
    next_hash: str
    keys: KeyCounter
    sigs: RunningStats
    nonauth: RunningStats
    inputs_total: int = 0
    inputs_identified: int = 0
    txs_total: int = 0


def _state_path(out_dir: Path) -> Path:
    return out_dir / "btc_collect_state.pkl"


def _load_state(out_dir: Path, end: int, n_blocks: int) -> _State | None:
    path = _state_path(out_dir)
    if not path.exists():
        return None
    with path.open("rb") as f:
        state = pickle.load(f)  # our own checkpoint file, written below
    if (state.end, state.n_blocks) != (end, n_blocks):
        raise ValueError(f"{path} belongs to a different run (end={state.end}, blocks={state.n_blocks}); delete it")
    return state


def _save_state(out_dir: Path, state: _State) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = _state_path(out_dir).with_suffix(".tmp")
    with tmp.open("wb") as f:
        pickle.dump(state, f)
    tmp.replace(_state_path(out_dir))  # atomic: a crash never leaves a half-written state


def collect(n_blocks: int, out_dir: Path, api: str = DEFAULT_API, end_height: int | None = None,
            checkpoints: Sequence[int] = (), save_every: int = 10, log=print) -> list[Path]:
    """Sample ``n_blocks`` blocks ending at ``end_height``, walking backwards via header links.

    One API request per block (the raw block). Each block's header hash and
    merkle root are verified locally. With ``checkpoints``, a snapshot is written
    to ``out_dir/<n>blk/`` after n blocks; all snapshots are windows ending at
    the same block. Progress is saved every ``save_every`` blocks and resumed
    automatically when the same command is re-run.
    """
    end = end_height if end_height is not None else int(get_text(f"{api}/blocks/tip/height")) - 6  # ~final
    marks = checkpoint_plan(n_blocks, checkpoints)
    state = _load_state(out_dir, end, n_blocks)
    if state is None:
        state = _State(end, n_blocks, 0, get_text(f"{api}/block-height/{end}"), KeyCounter(),
                       RunningStats(), RunningStats())
    else:
        log(f"  resuming after {state.done} blocks", file=sys.stderr)
    files: list[Path] = []

    while state.done < n_blocks:
        height = end - state.done
        raw = get_bytes(f"{api}/block/{state.next_hash}/raw")
        txs = parse_block(raw, expected_hash=state.next_hash)
        for tx in txs:
            state.txs_total += 1
            if tx.coinbase:
                continue
            state.inputs_total += tx.n_inputs
            state.inputs_identified += len(tx.pubkeys)
            for pk in tx.pubkeys:
                state.keys.add(pk)
            if tx.all_native_p2wpkh:
                state.sigs.add(tx.n_inputs)
                state.nonauth.add(tx.size - tx.auth_bytes)
        state.next_hash = block_header_fields(raw)[1]
        state.done += 1
        log(f"  block {height} ({len(txs):,} txs, merkle ok) - keys so far {len(state.keys):,}", file=sys.stderr)

        if state.done in marks:
            if state.nonauth.n == 0:
                raise ValueError("no all-P2WPKH transactions in the sampled blocks")
            s = state
            files += write_outputs(marks[s.done](out_dir), "btc", summary_row(f"btc-{height}-{end}", s.sigs, s.nonauth),
                                   s.keys, {
                "chain": "bitcoin", "api": api, "heights": [height, end], "blocks": s.done,
                "transactions": s.txs_total, "workload_sample_txs": s.nonauth.n,
                "inputs_with_visible_key": s.inputs_identified, "inputs_total": s.inputs_total,
                "key_coverage": round(s.inputs_identified / s.inputs_total, 4) if s.inputs_total else None,
                "integrity": "block hash and merkle root verified locally for every block",
                "notes": "keys counted per public key (P2WPKH native/nested, P2PKH); taproot/script spends "
                         "unidentified; reuse counts are truncated to the sampled window",
            })
        if state.done % save_every == 0 or state.done == n_blocks:
            _save_state(out_dir, state)
    _state_path(out_dir).unlink(missing_ok=True)
    return files
