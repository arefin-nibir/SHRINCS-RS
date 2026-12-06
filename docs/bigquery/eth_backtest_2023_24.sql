-- Backtest 2023-24: per-key reuse histograms for one earlier test year and the
-- 30-day training month just before it (no overlap):
--   train = [2023-10-18, 2023-11-17)
--   test  = [2023-11-17, 2024-11-11)   (360 days, same length as the paper's main test year)
-- Save the result as data/bigquery/eth_backtest_2023_24.csv  (columns win,uses,keys).
-- Same key definition and binning as eth_reuse_12m.sql: one sending address = one key;
-- exact rows for uses <= 2000, then ~5%-wide log bins.
WITH per_key AS (
  SELECT IF(block_timestamp < TIMESTAMP('2023-11-17'), 'train', 'test') AS win,
         from_address AS key, COUNT(*) AS uses
    FROM `bigquery-public-data.crypto_ethereum.transactions`
    WHERE block_timestamp >= TIMESTAMP('2023-10-18')
      AND block_timestamp <  TIMESTAMP('2024-11-11')
    GROUP BY win, from_address
)
SELECT win, CAST(uses AS FLOAT64) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses <= 2000 GROUP BY win, uses
UNION ALL
SELECT win, AVG(uses) AS uses, COUNT(*) AS keys
FROM per_key WHERE uses > 2000
GROUP BY win, CAST(FLOOR(LN(uses) / LN(1.05)) AS INT64)
ORDER BY win, uses;
