"""Low-memory collectors that sample real chain data from public APIs.

They produce the same files as the BigQuery queries in docs/TRACES.md
(``*_summary.csv`` for ``--utxo-trace``/``--account-trace``, ``*_reuse.csv`` for
``--reuse-hist``), plus a ``*_collect_meta.json`` provenance record. Blocks
are processed one at a time, so memory is bounded by the per-key counter.
"""
