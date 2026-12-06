-- Run first (scans well under 1 GB). Newest day in each public dataset.
-- Bitcoin tables are partitioned by month (timestamp_month / block_timestamp_month);
-- Ethereum tables by day (timestamp / block_timestamp).
SELECT 'bitcoin' AS chain, MAX(timestamp) AS newest
FROM `bigquery-public-data.crypto_bitcoin.blocks`
WHERE timestamp_month >= DATE_SUB(CURRENT_DATE(), INTERVAL 4 MONTH)
UNION ALL
SELECT 'ethereum', MAX(timestamp)
FROM `bigquery-public-data.crypto_ethereum.blocks`
WHERE timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 120 DAY);
