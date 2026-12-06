# Getting real chain traces on a low-memory machine

## Quick path: sample from public APIs (no account needed)

```bash
python -m pqc_bench collect btc --blocks 144  --data-dir data   # ~1 day of Bitcoin, ~10 min
python -m pqc_bench collect eth --blocks 1800 --data-dir data   # ~6 h of Ethereum, ~15 min
python -m pqc_bench model --utxo-trace data/btc_summary.csv --account-trace data/eth_summary.csv \
    --reuse-hist data/btc_reuse.csv --state-loss 0 0.05
```

* **Bitcoin** (`pqc_bench/collect/bitcoin.py`): downloads raw blocks from an
  Esplora API (default blockstream.info) and parses them locally.
  * **Reuse is counted per public key**, which is exact. Keys are read from
    P2WPKH witnesses (native or nested) and from P2PKH scriptSigs. The share of
    inputs where a key is visible is reported as `key_coverage`; Taproot and
    script spends are not covered.
  * The workload sample is the transactions whose inputs are all native P2WPKH.
    Their auth bytes are the exact witness bytes, not the 108 B approximation.
  * **Every block is verified locally**, with one request per block. The
    header must hash to the requested block. The merkle root is recomputed from
    all parsed txids. The BIP-141 witness commitment is recomputed from all
    wtxids, because the witness (keys, auth bytes) is what the model uses and
    the merkle root does not cover it. The collector walks backwards via each
    header's previous-block hash.
  * **Rate limits:** requests are spaced ≥ 1 s apart, and the collector backs off
    on HTTP 429. Progress is saved every 10 blocks; re-running the same command
    resumes the collection.
  * `--checkpoints 144 432` writes snapshots after 1 and 3 days, alongside the
    final window. All snapshots end at the same block, so one pass gives the
    window-length sensitivity analysis.
* **Ethereum** (`pqc_bench/collect/ethereum.py`): public JSON-RPC (default
  publicnode). The new-key fraction is exact per transaction (`nonce == 0`).
  Non-auth bytes are calldata + a 45 B envelope, which is an assumption.
* Memory is bounded by one block plus an 8-byte digest per distinct key.
  Each run writes `*_collect_meta.json` with the endpoint, block range and
  coverage, so that the paper can cite exactly what was sampled.
* **Short samples truncate reuse.** A key used once a week appears as used once
  in a one-day sample. Use these samples as preliminary evidence, and the
  BigQuery path below (or longer collections) for the paper's main results.

The ledger model (`python -m pqc_bench model`) is only as credible as its
workload. Without traces it falls back to the *assumed* naive workload, and
every result row is tagged `workload_source=assumed`. A publishable result
needs real traces.

## Memory budget: aggregate in the cloud, not on the laptop

The study is designed for a machine with **7 GB RAM**. WSL2 gets only ~3.5 GB
of that by default. A month of Ethereum is ~30M transactions, which is far too
big to download and load. So:

1. **Run the aggregation in Google BigQuery.** The public datasets
   `bigquery-public-data.crypto_bitcoin` and `crypto_ethereum` are free to
   query in the BigQuery sandbox (no credit card; 1 TB of scanned data per
   month at the time of writing). The queries below return **one row per
   month**, so the download is a few KB.
2. Feed those summary CSVs to the model. Each month becomes its own scenario,
   which gives you a **temporal-stability analysis** at no extra cost.
3. If you ever need raw traces, the loaders stream them in constant memory.
   The test suite checks this: streaming 300k rows must grow peak memory by
   under 40 MB.

Before each query, look at BigQuery's *"This query will process X GB"* estimate.
Always filter on `block_timestamp`: the tables are partitioned by it, which is
what keeps scans small. **Check the column names against the current schema**,
since they come from the blockchain-etl project and can change.

Optional: to give WSL more memory, create `C:\Users\<you>\.wslconfig` with
```
[wsl2]
memory=5GB
```
and run `wsl --shutdown`. This pipeline doesn't need it.

## UTXO summary (Bitcoin)

Sample: transactions whose inputs are all P2WPKH. Their witness per input is
item count (1) + sig length (1) + DER sig with sighash (≈72) + key length (1) +
compressed key (33) ≈ **108 B**. That constant is an approximation (low-R
signatures are 1 B shorter); state it in the paper.

```sql
SELECT
  FORMAT_TIMESTAMP('%Y-%m', t.block_timestamp)  AS period,
  COUNT(*)                                       AS n_tx,
  AVG(t.input_count)                             AS signatures_per_tx,
  AVG(t.size - 108 * t.input_count)              AS nonauth_mean,
  STDDEV_SAMP(t.size - 108 * t.input_count)      AS nonauth_sd
FROM `bigquery-public-data.crypto_bitcoin.transactions` AS t
WHERE t.block_timestamp >= TIMESTAMP('2025-07-01')
  AND t.block_timestamp <  TIMESTAMP('2026-07-01')
  AND NOT t.is_coinbase
  AND (SELECT LOGICAL_AND(i.type = 'witness_v0_keyhash') FROM UNNEST(t.inputs) AS i)
GROUP BY period
ORDER BY period
```
Save as `btc_monthly.csv`, then run
`python -m pqc_bench model --utxo-trace btc_monthly.csv`.

## Account summary (Ethereum)

`nonce == 0` marks the first transaction ever sent by an externally owned
account. Its share is therefore the **exact** new-key fraction f for a key
registry, with no history scan needed. This is the measured input that decides
which side of the crossover a real chain sits on.

The dataset has no raw transaction size. The approximation used here is
calldata length plus a fixed RLP envelope of ~110 B, including the 65 B
signature. That is an assumption; state it.

```sql
SELECT
  FORMAT_TIMESTAMP('%Y-%m', t.block_timestamp)  AS period,
  COUNT(*)                                       AS n_tx,
  1                                              AS signatures_per_tx,
  AVG(45 + DIV(LENGTH(t.input) - 2, 2))          AS nonauth_mean,
  STDDEV_SAMP(45 + DIV(LENGTH(t.input) - 2, 2))  AS nonauth_sd,
  COUNTIF(t.nonce = 0) / COUNT(*)                AS new_key_fraction
FROM `bigquery-public-data.crypto_ethereum.transactions` AS t
WHERE t.block_timestamp >= TIMESTAMP('2025-07-01')
  AND t.block_timestamp <  TIMESTAMP('2026-07-01')
GROUP BY period
ORDER BY period
```
Save as `eth_monthly.csv`, then run
`python -m pqc_bench model --account-trace eth_monthly.csv --state-weight 0 1 10`.

The `input` column (calldata) is the expensive one to scan. If the estimate is
too high, start with 3 months instead of 12.

## Per-key reuse distribution (for `--reuse-hist`)

> **Ready-to-run versions:** `docs/bigquery/*.sql` (1, 3 and 12 months per chain,
> with log-binned tails for the SHRINCS tree fit), plus a click-by-click guide in
> `docs/bigquery/README.md`. Analyse the downloads with
> `python scripts/analyze_bigquery.py data/bigquery results/bigquery`.

The reuse-aware model needs the **distribution** of how many times each key
signs, not only its mean. Stateful schemes (SHRINCS, XMSS, LMS) cost more the
more often a key is reused. Real distributions are heavy-tailed: most keys sign
once, while exchange or service keys sign thousands of times.

Output format `uses,keys`: exact rows for k ≤ 2000, which covers every
stateful capacity and the SHRINCS crossover (k≈343), plus **one tail row**
whose `uses` is the mean over all keys used more than 2000 times. Every cost
function is linear in k beyond those points, so the tail mean is exact enough.
The download is ~2,000 rows.

**Bitcoin** (a key = a P2WPKH address; each spend = one signature):
```sql
WITH per_key AS (
  SELECT a AS address, COUNT(*) AS uses
  FROM `bigquery-public-data.crypto_bitcoin.inputs` AS i, UNNEST(i.addresses) AS a
  WHERE i.block_timestamp >= TIMESTAMP('2025-07-01')
    AND i.block_timestamp <  TIMESTAMP('2026-07-01')
    AND i.type = 'witness_v0_keyhash'
  GROUP BY a
)
SELECT CAST(uses AS FLOAT64) AS uses, COUNT(*) AS keys FROM per_key WHERE uses <= 2000 GROUP BY uses
UNION ALL
SELECT AVG(uses) AS uses, COUNT(*) AS keys FROM per_key WHERE uses > 2000
ORDER BY uses
```

**Ethereum** (a key = an externally owned account):
```sql
WITH per_key AS (
  SELECT from_address, COUNT(*) AS uses
  FROM `bigquery-public-data.crypto_ethereum.transactions`
  WHERE block_timestamp >= TIMESTAMP('2025-07-01')
    AND block_timestamp <  TIMESTAMP('2026-07-01')
  GROUP BY from_address
)
SELECT CAST(uses AS FLOAT64) AS uses, COUNT(*) AS keys FROM per_key WHERE uses <= 2000 GROUP BY uses
UNION ALL
SELECT AVG(uses) AS uses, COUNT(*) AS keys FROM per_key WHERE uses > 2000
ORDER BY uses
```
Then run, for example:
`python -m pqc_bench model --reuse-hist btc_reuse.csv --state-loss 0 0.01 0.05 --portfolio all`
and repeat with `--portfolio conservative`.

**State the window bias in the paper.** Counting uses inside a window truncates
each key's lifetime reuse: keys active before or after the window are
undercounted. Report two window lengths (e.g. 3 and 12 months) to show how
sensitive the result is to that bias.

## Accepted file formats

| Format | Columns | Memory |
|---|---|---|
| Summary (recommended) | `period,n_tx,signatures_per_tx,nonauth_mean,nonauth_sd[,new_key_fraction]` | trivial |
| UTXO raw | `input_count,total_bytes,auth_bytes` | O(1), streamed |
| Account raw | `nonce,total_bytes,auth_bytes` | O(1), streamed |
| Account raw (fallback) | `sender,total_bytes,auth_bytes` (chronological) | ~70 B per distinct sender; over-estimates f |
| Reuse histogram | `uses,keys` (tail row may hold a mean `uses`) | trivial |

## Suggested experiment grid (all of it runs in < 1 GB)

| Factor | Levels |
|---|---|
| Time | 12 monthly periods per chain (stability of f and inputs/tx) |
| State weight λ | 0, 1, 10 (`--state-weight 0 1 10`) |
| Verification | `--verify-cores 1 8`, `--validation-budget` 0.5–2 s for fast chains |
| Migration | `--migrate-outputs N` (N from a UTXO-set statistic), `--block-share 0.05 0.1 0.25` |
