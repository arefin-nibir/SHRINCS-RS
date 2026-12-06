-- Per-key reuse histograms for EVERY Bitcoin input type (P2PKH, P2WPKH, Taproot, script types, ...),
-- for the training month and the 12-month test window, in one query.
--   win = 'train': [2025-10-07, 2025-11-06)   (the 30 days before the test window)
--   win = 'test' : [2025-11-06, 2026-11-01)   (the 12-month test window)
-- One key = one address. For P2PKH (pubkeyhash) and P2WPKH (witness_v0_keyhash) the address is a key hash;
-- for Taproot (witness_v1_taproot) it encodes the output key. Script types are returned too, for completeness.
-- Save the result as data/bigquery/btc_reuse_bytype.csv  (columns type,win,uses,keys).
-- Same binning as the other queries: exact rows for uses <= 2000, then ~5%-wide log bins.
-- Check the bytes-processed estimate before running (it scans ~13 months of inputs, like the 12-month query).
WITH per_key AS (
  SELECT i.type AS type,
         IF(i.block_timestamp < TIMESTAMP('2025-11-06'), 'train', 'test') AS win,
         a AS key, COUNT(*) AS uses
    FROM `bigquery-public-data.crypto_bitcoin.inputs` AS i, UNNEST(i.addresses) AS a
    WHERE i.block_timestamp >= TIMESTAMP('2025-10-07')
      AND i.block_timestamp <  TIMESTAMP('2026-11-01')
    GROUP BY type, win, a
)
SELECT type, win, CAST(uses AS FLOAT64) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses <= 2000 GROUP BY type, win, uses
UNION ALL
SELECT type, win, AVG(uses) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses > 2000
GROUP BY type, win, CAST(FLOOR(LN(uses) / LN(1.05)) AS INT64)
ORDER BY type, win, uses;
