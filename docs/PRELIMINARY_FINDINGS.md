# Preliminary findings: reuse-shaped hash-based signatures for blockchains

**Status: preliminary.** Real-chain samples are short (≤ 7 days Bitcoin, ≤ 24 h
Ethereum). Reuse is truncated to the sampling window, so lifetime reuse is
undercounted. The window analysis (F5) measures the effect, and every
SHRINCS-RS number for a longer window is **out-of-sample**: the tree is
trained on the shortest window, or on the other chain.

**Revision (2026-11-28).** SHRINCS is now modelled from the **draft BIP**
(github.com/SHRINCS/shrincs-bip, Aug 2026), not the Delving-2025 post. The BIP
has a 48 B key, 548-4,619 B stateful and 5,777 B stateless signatures, and
lets the signer choose the FXMSS tree shape. This changes the earlier
conclusions (see "What changed" at the end).

## Provenance

| | Bitcoin | Ethereum |
|---|---|---|
| Sample | blocks 976,872–977,879 (1,008 ≈ 7 d), snapshots at 1 d / 3 d / 7 d | blocks 26,503,620–26,510,819 (7,200 ≈ 24 h), snapshots at 6 h / 12 h / 24 h |
| Source | blockstream.info raw blocks; header hash, merkle root and BIP-141 witness commitment verified for every block | publicnode JSON-RPC |
| Transactions | 3,998,242 | 2,074,788 |
| Keys | 2,207,269 public keys; key visible for 81.1% of inputs | 659,540 senders |
| Files | `data/btc_window/*`, `results/window_btc*.csv` | `data/eth_window/*`, `results/window_eth.csv` |

Measured workload: Bitcoin has **1.83 signatures/tx** and 157 B non-auth per tx
(1 d sample). On Ethereum, **11.0–11.8% of transactions come from a brand-new
key** (`nonce == 0`), which is stable across windows. Sizes and timings of the
measured schemes come from `results/benchmark_results.csv` (liboqs 0.14,
libsecp256k1).

## F1. SHRINCS's cost on real reuse is decided by its tree shape

Bitcoin, 7 d, key revealed with every spend (bytes per signature, incl. key):

| SHRINCS-UXMSS (BIP default shape) | SHRINCS-BXMSS-20 | **SHRINCS-RS (this work)** | Falcon-512 | SNOVA-24-5-4 |
|---|---|---|---|---|
| 2,767 | 902 | **765** | 1,552 | 1,264 |

UXMSS is efficient only for keys that sign a few times. A real chain's
signatures come mostly from heavily reused keys: 39.4% of Bitcoin signatures in
7 d came from keys used more than 1,023 times. Those keys exhaust UXMSS's 256
leaves and pay the 5.8 KB stateless path. A balanced tree avoids that.

## F2. Reuse-shaped trees: the optimal shape is a Huffman tree on reuse survival

The q-th signature of every key uses the q-th shallowest leaf. The tree that
minimises total bytes over a population is therefore the Huffman tree with
weights w_q = #keys signing at least q times (`pqc_bench/model/shrincs.py`).
It has the **same key-generation cost** as BXMSS with as many leaves, needs
**no per-key prediction**, and needs **no verifier change** (FXMSS accepts any
shape). On Bitcoin (trained on 1 d) its first leaf sits at depth 4, and the
bulk of its leaves at depth 18–21.

**Out-of-sample and cross-chain:** bytes/signature, reveal policy, 2^20 leaves.

| Trained on ↓ / evaluated on → | BTC 1 d | BTC 3 d | BTC 7 d | ETH 6 h | ETH 24 h |
|---|---|---|---|---|---|
| BXMSS-20 (no training) | 902 | 902 | 902 | 902 | 902 |
| BTC 1 d | *732* | 757 | 765 | 752 | 756 |
| ETH 6 h | 714 | 740 | 748 | *721* | 725 |

The saving over the best prescribed shape is **−15% to −17% out-of-sample**,
including across chains. Against the best stateless scheme on a revealing
ledger it is **−39% vs SNOVA** and **−51% vs Falcon-512**. The per-key oracle
over all schemes is 736 B on BTC 7 d, so SHRINCS-RS alone comes within 4% of
it, with no prediction.

**Leaf budget** (Bitcoin, trained on 1 d, tested on 7 d):

| Leaves (keygen cost) | 2^8 | 2^12 | 2^16 | 2^20 | 2^24 |
|---|---|---|---|---|---|
| BXMSS | 2,752 | 2,429 | 837 | 902 | 966 |
| SHRINCS-RS | 2,704 | 2,347 | **727** | 765 | 830 |
| saving | −1.8% | −3.4% | −13.1% | −15.2% | −14.1% |

The leaf budget is the first-order parameter. Below ~2^16 leaves, the heavy
keys exhaust the tree within 7 days. Shape adds a further 13–15% at the
practical budgets. **Caveat:** 7 d undercounts lifetime reuse, so the best
budget over a key's lifetime is likely above 2^16. BXMSS-20's key generation
takes ≈5.5×10^8 SHA-256 compressions (BIP table): fine for software wallets,
slow for hardware wallets.

**Month scale: Bitcoin, 1 month** (BigQuery `crypto_bitcoin.inputs`, P2WPKH,
2026-10-02 to 2026-11-01; 25.4M signatures, 6.6M keys;
`data/bigquery/btc_reuse_1m.csv`). Reuse is far heavier than in 7 d:
- 51.4% of signatures come from keys used more than 1,023 times;
- 41.7% come from keys used more than 2^16 times;
- 11.6% come from keys used more than 2^20 times;
- the busiest key signed 1.77M times in the month.

| Leaves | BXMSS | RS trained on BTC 7 d | RS trained on ETH 24 h | RS in-sample |
|---|---|---|---|---|
| 2^16 | 2,581 | 2,494 (−3.4%) | 2,493 (−3.4%) | 2,491 |
| 2^20 | 1,065 | 968 (−9.0%) | 949 (−10.9%) | 944 |
| **2^22** | **934** | **838 (−10.3%)** | **814 (−12.8%)** | 786 (−15.8%) |
| 2^24 | 966 | 870 (−10.0%) | 846 (−12.4%) | 798 |

Two consequences:
1. **The best budget is ≈2^22 leaves, not 2^16.** Short samples hid the
   heaviest keys. Key generation at 2^22 is ≈4× BXMSS-20, which suits the
   services that own heavy keys; light wallets lose little with smaller trees.
2. **The shape saving holds out-of-sample but is smaller (−10% to −13%)** than
   in the week-scale data (−15% to −20%), and **training on longer windows
   matters** (in-sample −15.8%). A UTXO-style reveal policy still costs
   **814–838 B/sig vs Falcon-512's 1,552 (−46%)**. UXMSS, the draft's
   recommended default, is 3,386 B/sig.

**Month scale: Ethereum, 1 month** (BigQuery `crypto_ethereum.transactions`,
same dates; 53.3M transactions, 8.4M senders; `data/bigquery/eth_reuse_1m.csv`).
63.5% of senders sign once, and 43.6% of signatures come from senders with
more than 1,023 uses. The tail is lighter than Bitcoin's: 13.9% of signatures
come from senders above 2^16 uses, none above 2^20, and the busiest sender
made 676k transactions.

| Leaves | BXMSS | RS trained on ETH 24 h | RS trained on **BTC 1 m** | RS in-sample |
|---|---|---|---|---|
| 2^18 | 925 | 816 (−11.8%) | 814 (−12.0%) | 810 |
| **2^20** | **902** | **770 (−14.6%)** | **765 (−15.2%)** | 756 (−16.2%) |
| 2^22 | 934 | 802 (−14.1%) | 768 (−17.7%) | 757 |

Cross-chain at month scale in the other direction: RS trained on ETH 1 m and
tested on BTC 1 m gives 798 vs BXMSS-22's 934 (−14.6%). **Trees trained on a
month transfer across chains with −15% to −18%**, close to in-sample (−16% to
−19%). The best budget is chain-specific: ≈2^20 for Ethereum and ≈2^22 for
Bitcoin.

**Month scale: Bitcoin, 3 months** (2026-08-03 to 2026-11-01; 75.2M
signatures, 19.3M keys; `data/bigquery/btc_reuse_3m.csv`). 88.8% of keys sign
once. 43.7% of signatures come from keys above 2^16 uses and 29.5% from keys
above 2^20; the busiest key signed 3.36M times. UXMSS costs 3,370 B/sig.

| Leaves | BXMSS | RS trained on BTC 7 d | RS trained on **BTC 1 m** | RS trained on ETH 1 m | in-sample |
|---|---|---|---|---|---|
| 2^20 | 1,668 | 1,574 (−5.6%) | 1,550 (−7.1%) | 1,559 (−6.6%) | 1,549 |
| **2^22** | **934** | 840 (−10.1%) | **798 (−14.6%)** | 808 (−13.5%) | 795 (−14.9%) |
| 2^24 | 966 | 872 (−9.7%) | 808 (−16.3%) | 811 (−16.1%) | 799 |

**A tree fitted on one month is within 0.4 points of the in-sample optimum on
three months** (−14.6% vs −14.9% at 2^22). A week of training data is not
enough (−10%). The 2^22 budget still holds at 3 months: no key exceeded it.

**Month-scale headline** (`results/bigquery_2p22/`). The tree has 2^22
leaves, is **trained on 1 month and tested on 3 months**, all schemes,
reveal policy, bytes/signature:

| | ETH 3 m | BTC 3 m |
|---|---|---|
| Falcon-512 | 1,552 | 1,552 |
| SNOVA-24-5-4 (best stateless) | 1,264 | 1,264 |
| SHRINCS-UXMSS (draft default) | 3,191 | 3,370 |
| SHRINCS-BXMSS-22 | 934 | 934 |
| **SHRINCS-RS-2^22** | **770 (−50% vs Falcon, −17.5% vs BXMSS)** | **798 (−49%, −14.6%)** |
| Per-key oracle over all schemes | 760 | 790 |
| 5% state loss: RS alone | 1,023 | 1,049 |
| 5% state loss: **dual-leaf RS + SNOVA** | **827 (−19.2%)**, beats oracle 1,013 | **853 (−18.7%)**, beats oracle 1,042 |

SHRINCS-RS alone comes within **1.0–1.3% of the per-key oracle**, with no
reuse prediction and no verifier change. The ETH 3 m sample is 178M
transactions from 24.7M senders; BTC 3 m is 75.2M signatures from 19.3M keys.

**12 months, the strongest held-out test** (2025-11-06 to 2026-11-01).
- **Bitcoin:** 262.2M signatures, 72.7M keys; 90.9% of keys sign once. 19.8%
  of signatures come from keys above 2^20 uses and 10.7% from keys above 2^22;
  the busiest key signed 5.94M times.
- **Ethereum:** 748.6M transactions, 89.3M senders; 55.1% sign once. 6.8% of
  signatures come from senders above 2^20 uses; the busiest sender made 6.95M
  transactions.
- Files: `data/bigquery/*_reuse_12m.csv`.

Bytes/signature on the 12-month data, reveal policy. **RS trained on 1 month only:**

| Leaves | BTC BXMSS | BTC RS[1 m] | BTC RS[ETH 1 m] | BTC in-sample | ETH BXMSS | ETH RS[1 m] | ETH RS[BTC 1 m] | ETH in-sample |
|---|---|---|---|---|---|---|---|---|
| 2^20 | 1,524 | 1,391 (−8.7%) | 1,396 | 1,389 | 1,066 | 936 (−12.3%) | 940 | 933 |
| 2^22 | 1,067 | 914 (−14.4%) | 918 | 911 | 955 | 797 (−16.6%) | 803 | 794 |
| **2^23** | **950** | **785 (−17.4%)** | 788 (−17.0%) | 781 (−17.8%) | **950** | **777 (−18.2%)** | 786 (−17.3%) | 773 (−18.6%) |
| 2^24 | 966 | 793 | 790 | 782 | 966 | 781 | 792 | 774 |

- **The best budget for one year of reuse is 2^23 leaves on both chains.**
  Keygen is 8× BXMSS-20, about 4.4×10^9 SHA-256 compressions.
- **A tree trained on one month is within 0.4 points of the 12-month in-sample
  optimum on both chains.** A tree trained on the *other* chain is within 1.3
  points. The shape is a stable property of blockchain reuse, not of the
  sample.
- **The saving holds out-of-sample at 12 months:** 17–18% vs the best
  prescribed shape, **49–50% vs Falcon-512** (785 / 777 vs 1,552), and 38–39%
  vs SNOVA. UXMSS, the draft default, costs 3,182 / 3,136 B/sig.
- **Against the per-key oracle over all schemes** (`results/bigquery_2p23/`):
  BTC 785 vs 777 and ETH 777 vs 767, i.e. within 1.0–1.3%.
- **With 5% state loss, dual-leaf RS + SNOVA** costs BTC 841 vs RS alone 1,037
  (−18.9%) and ETH 834 vs 1,030 (−19.0%). Both beat the oracle (1,030 /
  1,020).
**Signer cost is shape-independent** (`scripts/verify_custom_shape.py`):
- Any binary tree with L leaves needs L WOTS+C keys plus L − 1 node hashes at
  key generation.
- A signer without a cache rebuilds exactly L − 1 leaves per signature for
  every shape, since the sibling subtrees partition the other leaves (checked
  by brute force for UXMSS, BXMSS and reuse-shaped trees).
- With the tree cached (2L − 1 nodes × 16 B = 32 MiB at 2^20), signing is one
  WOTS+C signature.
- Verification costs one hash per level of the signing leaf. Reuse-shaped
  trees need fewer bytes, so they also verify with fewer path hashes on average.

**Verified against the draft's reference implementation**
(github.com/SHRINCS/shrincs-bip at commit fdf8a5b; its own test suite passes,
14 tests). `scripts/verify_custom_shape.py --impl <shrincs-bip>/impl` uses the
reference WOTS+C, H and PRF primitives to:
- build a reuse-shaped tree (canonical Huffman positions);
- generate its key and sign in depth order;
- check every signature with the **unmodified `shrincs_verify`**.

Results:
- **All 256 leaves** of a 256-leaf tree trained on BTC 1 d (depths 1–12)
  verify.
- **64 signatures across all depths** of a **2^14-leaf tree trained on BTC
  1 m** (depths 1–18) verify. Key generation took 24 s in pure Python.
- Every length equals the model's `stateful_size(depth)`.
- Tampered messages and wrong contexts are rejected.

So reuse-shaped trees need **no verifier or consensus change** beyond the
draft. The signer's PRF domain uses a reserved shape byte (2); this is a
signer-side choice the verifier never sees.

The tail floor is a regulariser. Without it, the 1 d tree buries unseen leaves
at depth 37 and loses on longer windows (789 vs 765 B on BTC 7 d).

## F3. Dual-leaf (SHRINCS-RS + compact stateless leaf) for state-loss resilience

Under the BIP parameters, every SHRINCS-RS leaf is cheaper than Falcon, so a
dual-leaf address only switches leaves when the signing state is lost or the
leaves are exhausted. Its value is now **resilience**, not the main saving:

| Reveal policy, 5% state loss | SHRINCS-RS alone | **Dual-leaf RS + Falcon** | Oracle (no dual) |
|---|---|---|---|
| BTC 7 d (conservative) | 1,018 | **837 (−17.8%)** | 991 |
| ETH 24 h (conservative) | 980 | **798 (−18.5%)** | 964 |

A lost state falls back to Falcon (1.5 KB), not to the 5.8 KB stateless SHRINCS
path. At 0% loss the dual-leaf costs +4% (32 B Merkle path per spend).
**Security trade-off:** the address is only as strong as its weaker leaf (hash
*and* lattice assumptions).

## F4. Registry (account) ledgers: shape matters less, compact stateless schemes compete

With a registry, the key is written once and rotation resets the tree. So
UXMSS rotated every few uses (548 B leaves) is cheaper than any shaped tree:

| 0% / 5% state loss | Rotating UXMSS | SNOVA | Dual-leaf (rotating) | Oracle |
|---|---|---|---|---|
| BTC 7 d | **585** / 845 | 607 / 607 | 585 / **604** | 355 / 442 |
| ETH 24 h | 584 / 845 | **571** / **571** | 584 / 602 | 356 / 434 |

On registries the gap to the per-key oracle (~40%) stays open: the oracle
mixes schemes by reuse level. A registry-specific shape (trained for rotation)
is future work.

## F5. Window sensitivity

| Window | Signatures | Keys > 1,023 uses | UXMSS | SHRINCS-RS (trained 1 d / 6 h) | Oracle |
|---|---|---|---|---|---|
| BTC 1 d | 939,072 | 29.4% of sigs | 2,254 | 732 | 698 |
| BTC 3 d | 2,905,035 | 37.3% | 2,654 | 757 | 726 |
| BTC 7 d | 6,240,768 | 39.4% | 2,767 | 765 | 736 |
| ETH 6 h | 517,710 | 20.8% | 2,206 | 720 | 704 |
| ETH 24 h | 2,074,788 | 24.7% | 2,351 | 724 | 708 |

UXMSS's penalty grows with the window, while SHRINCS-RS stays within 4–5% of
the oracle at every window. Its absolute cost rises only 4.5% (1 d → 7 d) on
held-out data.

## F6. Fixed-capacity schemes (XMSS/LMS) cannot serve real reuse on revealing ledgers

XMSS-10 (1,023 signatures/key) cannot serve **39.4%** (BTC 7 d) and **24.7%**
(ETH 24 h) of signatures; these are lower bounds that grow with the window.

## F7. Measured throughput cost (aggregate model)

| Scenario | Best PQ | Falcon-512 | ML-DSA-44 |
|---|---|---|---|
| Bitcoin SegWit, real workload | SNOVA 27.9% of ECDSA | 23.6% | — |
| Account registry, measured f = 0.110 | SNOVA 64.0% | 43.2% | 17.3% |

## What changed vs. the Delving-2025 parameters

The earlier version used size(q) = min(292 + 16q, 5,776) + 16 with a 32 B key
(the Delving formula is with a 16 B key). With it, SHRINCS grew without bound
in q, so a dual-leaf switch to Falcon after 75 uses saved ~40–48%. The BIP's
signatures are larger per leaf (548 vs 324 B), but the BIP allows balanced and
custom trees, which grow only logarithmically. Those claims (old F1/F3) are
therefore **superseded**. The legacy profile remains available
(`legacy_shrincs_profile()`) for a sensitivity appendix.

## Novelty position (literature check, 2026-11-28; search-engine coverage only)

- **Anticipated:**
  - multiple PQ schemes as leaves of one P2MR/Taproot output (Heilman,
    "Algorithm Agility for Bitcoin", bitcoin-dev; postquantum.com 2026);
  - a stateful + stateless combination under one key (SHRINCS itself).
- **Invited but not done:** the BIP explicitly "encourages further research
  into other tree shapes".
- **Not found:** an FXMSS/XMSS tree shape derived from empirical reuse
  distributions (Huffman on reuse survival); evaluation of PQ signature
  choices on measured per-key reuse histograms. The closest measurement work
  (cite it): Stütz et al., "Reuse of Public Keys Across UTXO and Account-Based
  Cryptocurrencies", FC 2026 (arXiv 2601.19500).
- **To check by hand:** a hybrid lattice + XMSS paper at iris.polito.it
  (handle 11583/3006648; the agent was blocked, HTTP 403); ePrint 2025/2203
  (Kudinov & Nick) full text; whether "optimal unbalanced Merkle trees for
  non-uniform usage" exists for XMSS/LMS in the hash-based signature literature
  (the Huffman link is classical, so frame the contribution as the
  application, its validity under FXMSS, and its empirical evaluation).

## Open items before submission

1. Month-scale reuse histograms (BigQuery, `docs/TRACES.md`) to fix the leaf
   budget for lifetime reuse and confirm out-of-sample savings.
2. Measure signing time and memory of deep vs. shallow FXMSS leaves (signer
   cost differs by shape even at equal keygen).
3. Registry-specific shape (training with rotation), to close the F4 gap.
4. Taproot coverage (19% of Bitcoin inputs have no visible key).
5. Model P2MR control-block bytes precisely for every scheme.
6. Privacy: does a population-wide shape leak anything? (All keys share one
   shape, and leaf depth reveals the use count, as it already does in UXMSS.)
