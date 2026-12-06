-- Per-key reuse histograms, Bitcoin P2WPKH, for three 30-day TRAINING windows that lie entirely
-- BEFORE the 12-month test window (which starts 2025-11-06). Fixes the train/test overlap:
--   win 0 = [2025-10-07, 2025-11-06)   (the month just before the test window)
--   win 1 = [2025-09-07, 2025-10-07)
--   win 2 = [2025-08-08, 2025-09-07)
-- Save the result as data/bigquery/btc_reuse_pretest.csv  (columns win,uses,keys).
-- Same binning as the other queries: exact rows for uses <= 2000, then ~5%-wide log bins.
WITH per_key AS (
  SELECT DIV(DATE_DIFF(DATE '2025-11-06', DATE(i.block_timestamp), DAY) - 1, 30) AS win,
         a AS key, COUNT(*) AS uses
    FROM `bigquery-public-data.crypto_bitcoin.inputs` AS i, UNNEST(i.addresses) AS a
    WHERE i.block_timestamp >= TIMESTAMP('2025-08-08')
      AND i.block_timestamp <  TIMESTAMP('2025-11-06')
      AND i.type = 'witness_v0_keyhash'   -- one P2WPKH address = one public key
    GROUP BY win, a
)
SELECT win, CAST(uses AS FLOAT64) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses <= 2000 GROUP BY win, uses
UNION ALL
SELECT win, AVG(uses) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses > 2000
GROUP BY win, CAST(FLOOR(LN(uses) / LN(1.05)) AS INT64)
ORDER BY win, uses;
