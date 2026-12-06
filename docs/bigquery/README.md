# Month-scale reuse histograms from BigQuery (browser only, no install)

These six queries give the per-key reuse distribution over 1, 3 and 12 months
for Bitcoin and Ethereum. All windows end on 2026-11-01. The results are a few
thousand rows each and feed `scripts/analyze_bigquery.py`.

## One-time setup (≈ 5 min)

1. Open <https://console.cloud.google.com/bigquery> and sign in with your
   Google account.
2. Accept the terms and create a project when asked (any name, e.g.
   `pqc-reuse`). The **BigQuery sandbox** needs no credit card; it includes
   1 TB of query scanning per month.

## For each query

1. Run `00_freshness.sql` first. It shows the newest date in each dataset. If
   either is before 2026-11-01, change the dates in all six queries to a date
   both datasets cover, keeping them aligned.
2. Paste the query into the editor. **Before running, read the estimate at the
   top right ("This query will process … GB").** Expected: Bitcoin 12 m is the
   largest (roughly 100–300 GB), Ethereum is smaller, and all six together
   should stay under the 1 TB monthly allowance. If the 12-month estimates push
   the total over, run the 1 m and 3 m queries first and the 12 m ones next
   month.
3. Click **Run**. When it finishes, use **Save results → CSV (local file)**.
4. Save the file as `data/bigquery/<query name>.csv`, e.g. `btc_reuse_12m.csv`.

| Query | Save as |
|---|---|
| `btc_reuse_1m.sql` | `data/bigquery/btc_reuse_1m.csv` |
| `btc_reuse_3m.sql` | `data/bigquery/btc_reuse_3m.csv` |
| `btc_reuse_12m.sql` | `data/bigquery/btc_reuse_12m.csv` |
| `eth_reuse_1m.sql` | `data/bigquery/eth_reuse_1m.csv` |
| `eth_reuse_3m.sql` | `data/bigquery/eth_reuse_3m.csv` |
| `eth_reuse_12m.sql` | `data/bigquery/eth_reuse_12m.csv` |

If "Save results" offers only Google Drive or Sheets for a large result, use
**Google Drive (CSV)** and download it from Drive. These results are small
(about 2,150 rows), so the local CSV option should work.

## Then

```bash
python scripts/analyze_bigquery.py data/bigquery results/bigquery
```

This trains the reuse-shaped tree on each short window and tests it on the
longer ones and on the other chain. It also sweeps the leaf budget, which is
the main open question from `docs/PRELIMINARY_FINDINGS.md`.

## What the queries measure (state this in the paper)

- **Bitcoin:** a key is a P2WPKH address (one public-key hash), and each input
  spending it is one signature. Taproot and other script types are excluded;
  that matches the 7-day sample's scope.
- **Ethereum:** a key is a sending account (EOA), and each transaction is one
  signature. Contract-wallet and 4337 user operations are not separated out.
- Reuse is counted inside the window, so keys active before the window are
  undercounted. The three window lengths measure how much that matters.

## Disjoint training windows (fixes the train/test overlap)

The 1-month window (2026-10-02 to 2026-11-01) lies inside the 12-month test
window (2025-11-06 to 2026-11-01), so "trained on 1 month, tested on 12" is not
strictly out-of-sample. `btc_reuse_pretest.sql` and `eth_reuse_pretest.sql`
return three 30-day histograms that end before the test window starts
(`win` 0 = the month just before it, 1 and 2 = the two months before that).
Save them as `data/bigquery/btc_reuse_pretest.csv` and
`data/bigquery/eth_reuse_pretest.csv` (columns `win,uses,keys`). Training on
`win` 0 gives a truly out-of-sample result; the three windows together give a
spread across training months.

## All Bitcoin input types (Taproot, legacy P2PKH)

`btc_reuse_bytype.sql` returns reuse histograms for every Bitcoin input type,
for the training month and the 12-month test window, in one query (columns
`type,win,uses,keys`). Save it as `data/bigquery/btc_reuse_bytype.csv`. It
extends the P2WPKH-only measurement to legacy P2PKH and Taproot key-path
outputs, which the paper lists as a limitation.

## Multi-year backtest (three earlier test years)

The paper's test year is 2025-11-06 to 2026-11-01. These six queries give three
earlier test years of the same length (360 days), each with the 30-day training
month just before it, so the windows line up back to back with no gaps:

| Query | Training month | Test year | Save as |
|---|---|---|---|
| `btc_backtest_2024_25.sql` | 2024-10-12 to 2024-11-10 | 2024-11-11 to 2025-11-05 | `data/bigquery/btc_backtest_2024_25.csv` |
| `btc_backtest_2023_24.sql` | 2023-10-18 to 2023-11-16 | 2023-11-17 to 2024-11-10 | `data/bigquery/btc_backtest_2023_24.csv` |
| `btc_backtest_2022_23.sql` | 2022-10-23 to 2022-11-21 | 2022-11-22 to 2023-11-16 | `data/bigquery/btc_backtest_2022_23.csv` |
| `eth_backtest_2024_25.sql` | same | same | `data/bigquery/eth_backtest_2024_25.csv` |
| `eth_backtest_2023_24.sql` | same | same | `data/bigquery/eth_backtest_2023_24.csv` |
| `eth_backtest_2022_23.sql` | same | same | `data/bigquery/eth_backtest_2022_23.csv` |

Each result has columns `win,uses,keys` with `win` = `train` or `test`, about
4,000 rows. Key definitions and binning are the same as in the 12-month queries.

**Cost.** Each query scans about as much as the corresponding 12-month query
plus one month. Six of them can exceed the sandbox's 1 TB monthly allowance, so
read each estimate before running. If the total is too high, run the Bitcoin
queries first (most recent year first) and the rest in the following month; the
analysis uses whichever years are present.

Then run `python scripts/analyze_backtest.py`. It always includes the paper's
own year and writes `paper/tables/backtest.tex`, `paper/tables/backtest_aging.tex`
and `paper/numbers_bt.tex`.
