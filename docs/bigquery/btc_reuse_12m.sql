-- Per-key reuse histogram, Bitcoin P2WPKH: one key = one address; one input = one signature.
-- Window: the 360 days before END_DATE. Save the result as data/bigquery/btc_reuse_12m.csv
-- Output columns uses,keys: exact rows for uses <= 2000, then ~5%-wide log bins
-- (uses = mean uses in the bin), which keeps the tail's shape for the tree fit.
-- Window ends 2026-11-01 (exclusive). Literal dates let BigQuery prune partitions; if you change them, keep all six queries aligned.
WITH per_key AS (
  SELECT a AS key, COUNT(*) AS uses
    FROM `bigquery-public-data.crypto_bitcoin.inputs` AS i, UNNEST(i.addresses) AS a
    WHERE i.block_timestamp >= TIMESTAMP('2025-11-06')
      AND i.block_timestamp <  TIMESTAMP('2026-11-01')
      AND i.type = 'witness_v0_keyhash'   -- one P2WPKH address = one public key
    GROUP BY a
)
SELECT CAST(uses AS FLOAT64) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses <= 2000 GROUP BY uses
UNION ALL
SELECT AVG(uses) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses > 2000
GROUP BY CAST(FLOOR(LN(uses) / LN(1.05)) AS INT64)
ORDER BY uses;
