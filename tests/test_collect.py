"""Collector tests on hand-built transactions (no network)."""

import hashlib
import unittest

from pqc_bench.collect.bitcoin import _Reader, block_header_fields, merkle_root, parse_block, parse_tx
from pqc_bench.collect.common import KeyCounter
from pqc_bench.collect.ethereum import calldata_bytes

SIG = b"\x30" + b"\x11" * 70 + b"\x01"  # 72-byte DER-looking signature incl. sighash
PK = b"\x02" + b"\x22" * 32  # compressed public key
PK2 = b"\x03" + b"\x33" * 32


def _vi(n: int) -> bytes:
    return bytes([n]) if n < 0xFD else b"\xfd" + n.to_bytes(2, "little")


def _push(b: bytes) -> bytes:
    return _vi(len(b)) + b


def _tx(inputs: list[tuple[bytes, bytes]], witnesses: list[list[bytes]] | None, coinbase=False,
        extra_out: bytes | None = None) -> bytes:
    """inputs: (prevout_txid, scriptSig). Returns serialised tx (segwit iff witnesses)."""
    body = _vi(len(inputs))
    for prev, script in inputs:
        body += (b"\x00" * 32 if coinbase else prev) + b"\x00\x00\x00\x00" + _push(script) + b"\xff" * 4
    outs = [b"\x00\x14" + b"\x44" * 20] + ([extra_out] if extra_out else [])
    body += _vi(len(outs)) + b"".join((5000).to_bytes(8, "little") + _push(s) for s in outs)
    wit = b""
    if witnesses:
        for items in witnesses:
            wit += _vi(len(items)) + b"".join(_push(i) for i in items)
    return b"\x02\x00\x00\x00" + (b"\x00\x01" if witnesses else b"") + body + wit + b"\x00" * 4


def _txid(tx_no_witness: bytes) -> str:
    return hashlib.sha256(hashlib.sha256(tx_no_witness).digest()).digest()[::-1].hex()


class BitcoinParserTest(unittest.TestCase):
    def test_native_p2wpkh(self):
        raw = _tx([(b"\xaa" * 32, b""), (b"\xbb" * 32, b"")], [[SIG, PK], [SIG, PK2]])
        info = parse_tx(_Reader(raw))
        self.assertEqual(info.size, len(raw))
        self.assertTrue(info.all_native_p2wpkh)
        self.assertEqual(info.pubkeys, [PK, PK2])
        self.assertEqual(info.auth_bytes, 2 * (1 + 1 + 72 + 1 + 33))  # exact witness bytes
        legacy_form = _tx([(b"\xaa" * 32, b""), (b"\xbb" * 32, b"")], None)
        self.assertEqual(info.txid, _txid(legacy_form))  # txid excludes marker, flag, witness

    def test_legacy_p2pkh_and_nested(self):
        legacy = parse_tx(_Reader(_tx([(b"\xaa" * 32, _push(SIG) + _push(PK))], None)))
        self.assertEqual(legacy.pubkeys, [PK])
        self.assertFalse(legacy.all_native_p2wpkh)
        nested = parse_tx(_Reader(_tx([(b"\xaa" * 32, _push(b"\x00\x14" + b"\x55" * 20))], [[SIG, PK]])))
        self.assertEqual(nested.pubkeys, [PK])
        self.assertFalse(nested.all_native_p2wpkh)  # P2SH-wrapped, excluded from the workload sample

    def test_taproot_key_unidentified(self):
        info = parse_tx(_Reader(_tx([(b"\xaa" * 32, b"")], [[b"\x77" * 64]])))
        self.assertEqual(info.pubkeys, [])
        self.assertFalse(info.all_native_p2wpkh)

    @staticmethod
    def _block(*spends: bytes) -> bytes:
        """Valid block: coinbase with a correct BIP-141 witness commitment + header merkle root."""
        reserved = b"\x00" * 32
        wroot = merkle_root(["00" * 32] + [parse_tx(_Reader(t)).wtxid for t in spends])
        commitment = hashlib.sha256(hashlib.sha256(wroot + reserved).digest()).digest()
        cb = _tx([(b"", b"\x03\x01\x02\x03")], [[reserved]], coinbase=True,
                 extra_out=bytes.fromhex("6a24aa21a9ed") + commitment)
        txs = (cb, *spends)
        ids = [parse_tx(_Reader(t)).txid for t in txs]
        header = b"\x01\x00\x00\x00" + b"\x99" * 32 + merkle_root(ids) + b"\x00" * 12
        return header + _vi(len(txs)) + b"".join(txs)

    def test_block_and_coinbase(self):
        spend = _tx([(b"\xaa" * 32, b"")], [[SIG, PK]])
        block = self._block(spend)
        txs = parse_block(block, expected_hash=block_header_fields(block)[0])
        self.assertTrue(txs[0].coinbase)
        self.assertEqual(txs[1].pubkeys, [PK])
        self.assertEqual(block_header_fields(block)[1], (b"\x99" * 32)[::-1].hex())  # prev-hash link
        with self.assertRaises(ValueError):
            parse_block(block + b"\x00")  # trailing garbage is detected

    def test_integrity_checks(self):
        spend = _tx([(b"\xaa" * 32, b"")], [[SIG, PK]])
        block = self._block(spend)
        parse_block(block)  # sanity: the untampered block verifies
        with self.assertRaises(ValueError):
            parse_block(block, expected_hash="00" * 32)  # header does not hash to the requested block

        witness_pk = block.rindex(PK)  # the public key lives in the witness (not covered by txids)
        tampered = bytearray(block)
        tampered[witness_pk + 5] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "witness commitment"):
            parse_block(bytes(tampered))

        output = block.rindex(b"\x44" * 20)  # last output script (covered by the txid merkle root)
        tampered = bytearray(block)
        tampered[output] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "merkle root"):
            parse_block(bytes(tampered))

    def test_merkle_odd_count_duplicates_last(self):
        a, b, c = ("11" * 32, "22" * 32, "33" * 32)
        self.assertEqual(merkle_root([a, b, c]), merkle_root([a, b, c, c]))
        self.assertEqual(merkle_root([a]), bytes.fromhex(a)[::-1])

    def test_resume_state_roundtrip(self):
        import tempfile
        from pathlib import Path

        from pqc_bench.collect.bitcoin import _load_state, _save_state, _State
        from pqc_bench.stats import RunningStats

        keys, sigs, nonauth = KeyCounter(), RunningStats(), RunningStats()
        keys.add(PK)
        sigs.add(2)
        nonauth.add(150)
        with tempfile.TemporaryDirectory() as tmp:
            _save_state(Path(tmp), _State(100, 10, 3, "ab" * 32, keys, sigs, nonauth, 7, 6, 5))
            s = _load_state(Path(tmp), 100, 10)
            self.assertEqual((s.done, s.next_hash, len(s.keys), s.nonauth.mean, s.txs_total), (3, "ab" * 32, 1, 150, 5))
            with self.assertRaises(ValueError):
                _load_state(Path(tmp), 100, 20)  # a different run must not silently resume


class CommonTest(unittest.TestCase):
    def test_histogram_with_tail(self):
        c = KeyCounter()
        for key, uses in (("a", 1), ("b", 1), ("c", 3), ("d", 2500), ("e", 3500)):
            for _ in range(uses):
                c.add(key)
        self.assertEqual(c.histogram_rows(), [
            {"uses": 1, "keys": 2}, {"uses": 3, "keys": 1}, {"uses": 3000.0, "keys": 2}])

    def test_calldata(self):
        self.assertEqual(calldata_bytes("0x"), 0)
        self.assertEqual(calldata_bytes("0xa9059cbb" + "00" * 64), 68)


if __name__ == "__main__":
    unittest.main()
