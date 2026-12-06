# Blockchain × Post-Quantum Signatures

Benchmarks a classical baseline against post-quantum signature schemes, then
uses a **ledger-aware, trace-driven model** to find which scheme is cheapest
for which blockchain design and key-reuse pattern.

## SHRINCS-RS: reuse-shaped hash-based signatures

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24887069.svg)](https://doi.org/10.5281/zenodo.24887069)

This repository also contains the code and data behind the paper
*Toward Quantum-Safe Blockchain Networks: Reuse-Shaped Hash-Based Signatures
Fitted to Real Key-Reuse Data*. SHRINCS-RS chooses the Merkle-tree shape of a
SHRINCS key (draft BIP) from measured key reuse: the optimal shape is a Huffman
tree over the reuse survival function, a 24-number block shape loses under one
byte against it, and a data-free Elias-delta tree needs no data at all.

**Data.** `docs/bigquery/*.sql` are the BigQuery queries (public
`crypto_bitcoin` and `crypto_ethereum` datasets); their aggregated results are in
`data/bigquery/` (per-key reuse histograms, no addresses). See
`docs/bigquery/README.md` for windows and how to rerun them.

**Reproduce the paper's numbers, tables and figures** (Python 3.12, `pip install -r requirements.txt`):

```bash
python scripts/make_paper_assets.py      # datasets, headline, transfer, leaf budget, figures
python scripts/strategies_pretest.py     # headline strategies on the disjoint training month
python scripts/make_paper_extensions.py  # entropy bound, rotation, block space, privacy
python scripts/make_paper_review.py      # key policy, top-k, bootstrap, privacy/size, signer memory
python scripts/analyze_bytype.py         # all Bitcoin key types
python scripts/make_paper_universal.py   # block and data-free (Elias-delta) shapes
python scripts/analyze_backtest.py       # four consecutive test years
```

Outputs go to `paper/data/`, `paper/tables/`, `paper/figures/` and `paper/numbers*.tex`.

**Native benchmarks** (C, OpenSSL; Linux or WSL):

```bash
gcc -O3 -march=native -pthread scripts/bench/shrincs_native.c -o shrincs_native -lcrypto
./shrincs_native 23 12 1024            # key generation of a 2^23-leaf key, frontier rebuild time
gcc -O3 -march=native -pthread scripts/bench/shrincs_block_signer.c -o shrincs_block_signer -lcrypto
./shrincs_block_signer toy 23 -1 12 1 0          # verify every authentication path (fast stand-in hash)
./shrincs_block_signer sha 23 -1 12 4194304 20000 # time the log-space signer with the SHRINCS hash workload
```

Both are timing models of the draft's stateful hash workload, not interoperable
implementations. Measured outputs are in `results/native_bench_*.txt` and
`results/block_signer_*.txt`.

## Schemes

| Key | Algorithm | Family | NIST level | Status of the measured implementation |
|---|---|---|---|---|
| `ecdsa-secp256k1` | ECDSA-secp256k1 | ECC | – | classical baseline via **libsecp256k1** (Bitcoin Core's library, `coincurve`) |
| `ecdsa-secp256k1-openssl` | ECDSA-secp256k1-OpenSSL | ECC | – | same curve via OpenSSL, for comparison only (~10× slower, no optimised secp256k1 code) |
| `ecdsa-p256` | ECDSA-P256 | ECC | – | classical, NIST curve (optional) |
| `ml-dsa-44` | ML-DSA-44 | Lattice | 2 | FIPS 204 |
| `falcon-512`, `falcon-padded-512` | Falcon-512 | Lattice (NTRU) | 1 | Round-3 Falcon; FIPS 206 (FN-DSA) still a draft |
| `sphincs-128f`, `sphincs-128s` | SPHINCS+/SLH-DSA | Hash-based | 1 | FIPS 205 if liboqs provides `SLH_DSA_*`, otherwise Round-3 SPHINCS+ (reported as such) |
| `mayo-1`, `mayo-2` | MAYO | Multivariate | 1 | NIST additional signatures, Round 3 |
| `snova-24-5-4` | SNOVA | Multivariate | 1 | NIST additional signatures, Round 3 |
| `uov-ip-pkc` | UOV | Multivariate | 1 | NIST additional signatures, Round 3 |
| `xmss-sha2-10-192`, `xmss-sha2-10-256` | XMSS | Hash-based, **stateful** (1,023 sigs/key) | – | NIST SP 800-208 |
| *(model only)* | LMS_SHA256_H5_W8 | Hash-based, stateful (32 sigs/key) | – | SP 800-208; sizes from spec (liboqs LMS is verify-only) |
| *(model only)* | SHRINCS (UXMSS, BXMSS-20, reuse-shaped) | Hash-based, stateful FXMSS tree + stateless fallback | 1 | **draft BIP** (Aug 2026), unaudited |

Groups: `core` (the original four), `all` (default), `stateful`, `classical` (backend comparison).

## Usage

```bash
python -m pqc_bench                                   # bench -> model -> plot
python -m pqc_bench list                              # availability + implementation status
python -m pqc_bench bench -a core -n 500 -w 20
python -m pqc_bench model --utxo-trace btc.csv --account-trace eth.csv --state-weight 0 1 10
python -m pqc_bench model --new-key-fraction 0.02     # assumed f (flagged as assumed in outputs)
python -m pqc_bench model --migrate-outputs 50000000 --block-share 0.1
python -m pqc_bench model --reuse-hist btc_reuse.csv --state-loss 0 0.01 0.05 --portfolio conservative
python -m pqc_bench collect btc --blocks 144 --data-dir data     # real data, public API, low memory
python -m pqc_bench collect eth --blocks 1800 --data-dir data
python -m pqc_bench plot
python -m unittest discover -s tests
```

`docs/TRACES.md` describes how to get real Bitcoin and Ethereum traces.

### Outputs (`results/`)
| File | Content |
|---|---|
| `benchmark_results.csv` | timing stats (µs), sizes, standardisation status, key-recovery support |
| `environment.json` | platform + library versions + run config |
| `model_capacity.csv` | per scenario × scheme: auth bytes, capacity units, tx/block, TPS, relative TPS, binding constraint (size vs verification), block validation time, ledger and state growth/year, and the **source** of every input (trace / assumed / protocol) |
| `model_crossover.csv` | cheapest PQ scheme for each range of new-key fraction f (exact crossover points) |
| `model_sweep.csv` | auth bytes per signature vs f for every PQ scheme |
| `model_migration.csv` | time to migrate N exposed outputs |
| `model_reuse_curve.csv` | bytes per signature vs uses of one key, per scheme and key policy (data-independent) |
| `model_reuse_schemes.csv` | per scheme: bytes/signature over the reuse distribution, share of signatures that are infeasible (capacity exceeded), best rotation period |
| `model_reuse_strategies.csv` | best single scheme vs **two-class** vs **oracle** reuse-adaptive policy |
| `model_reuse_buckets.csv` | winning scheme for every reuse count |
| `charts/` | speed, sizes, relative TPS by ledger, crossover, reuse curve |

## The ledger model

The cost of a signature scheme on a chain depends on three ledger mechanisms
(`pqc_bench/model/ledger.py`):

1. **Public-key placement.** In a UTXO chain or a stateless account chain, the key
   is *revealed with every signature*. With a *key registry*, the key is written
   once, the first time an account signs, and kept in state.
2. **Key recovery.** ECDSA's 65-byte (r, s, v) signature lets the verifier recover
   the key, so Ethereum carries no key at all. No NIST PQ scheme can do this.
3. **Witness discount.** SegWit counts signature and key bytes at ¼ weight toward
   the block limit, but nodes still store them in full.

The per-signature auth cost on a registry ledger is linear in the new-key
fraction f: `sig + f·pk·(1+λ)`, where λ prices state bytes relative to history
bytes. Schemes A and B swap ranking at
`f* = (sig_B − sig_A) / ((pk_A − pk_B)(1+λ))`, so the "which scheme wins"
answer is closed-form (`model/crossover.py`). On real Ethereum, f is measured
exactly as the share of transactions with `nonce == 0`.

Throughput takes the smaller of a **size bound** (block capacity ÷ capacity
units per tx) and a **verification bound** (validation budget × cores ÷
verify time per tx). The output reports which bound applies.

## Reuse-adaptive signature profiles (`model/reuse.py`)

The aggregate model summarises reuse in one number, f. That is exact for
stateless schemes, but blockchain-specialised **stateful** hash-based schemes
cost differently for each key, depending on how often that key signs:

| Kind | Per-key cost for k signatures | Failure mode |
|---|---|---|
| stateless | k·(sig + pk) revealed, or pk + k·sig registered | none |
| fixed stateful (XMSS, LMS) | constant sig, ≤ capacity per key | a reused UTXO address past capacity is **infeasible** (cannot rotate) |
| tree-shaped stateful (SHRINCS) | Σ size(depth of q-th leaf), then 5,777 B stateless | depends on the FXMSS tree shape |

The input is therefore the **per-key reuse distribution** (`uses,keys`), not its
mean. On real chains that distribution is heavy-tailed. The model compares:

- **best single scheme**: what all prior evaluations implicitly assume;
- **two-class policy**: scheme A for keys used ≤ T times, B otherwise. Wallets
  can approximate this from address role (single-use change/HD addresses vs.
  published reusable ones);
- **oracle**: the best scheme for each reuse count, an upper bound on what
  reuse-awareness can save.

It also models **state loss** (`--state-loss p`). The key's signatures then fall
back to SHRINCS's stateless path, or for XMSS/LMS to an attached SLH-DSA-128s
leaf (P2MR-style). Under a key registry, growing schemes may rotate keys, and
the optimal rotation period is reported. `--portfolio conservative` drops the
NIST on-ramp candidates (MAYO, SNOVA, UOV) to test whether conclusions depend
on less-mature schemes.

### Dual-leaf addresses (no reuse prediction needed)

The two-class policy assumes the wallet knows in advance whether a key will be
heavily reused. A **dual-leaf address** removes that assumption. It is a
P2MR-style commitment to a stateful leaf (SHRINCS/XMSS/LMS) *and* a compact
stateless leaf (Falcon, SNOVA, …). Each spend uses the leaf that is cheaper at
the key's current use count. The stateful leaf's marginal cost never
decreases, so the per-spend optimum is a single switch point q_s, e.g. q_s = 75
for SHRINCS + Falcon-512 on a revealing ledger. A lost signing state, or an
exhausted XMSS/LMS key, falls through to the stateless leaf, not to a 5.8 KB
SPHINCS+ path. The cost is one 32 B Merkle-path hash per spend.

**Security caveat:** an address is only as strong as its weaker leaf, so
SHRINCS + Falcon rests on hash *and* lattice assumptions, whereas plain SHRINCS
needs only hash assumptions. Treat this as a size/assumption trade-off, not a
free win. On registry ledgers without state loss, SHRINCS with frequent key
rotation stays cheaper; the dual-leaf model does not rotate keys.

### Reuse-shaped SHRINCS trees (`model/shrincs.py`)

The SHRINCS draft BIP verifies signatures from *any* FXMSS tree shape and
prescribes two: unbalanced (UXMSS, 548 B growing ~16 B per use, 256 signatures)
and balanced (BXMSS-d, constant size). A wallet signs with its leaves in depth
order, so the q-th signature of every key uses the q-th shallowest leaf, and
the population's total bytes are Σ_q w_q · size(depth_q), with w_q = the number
of keys that sign at least q times. Minimising that over binary trees with L
leaves is the **Huffman problem on the reuse survival function**. The
resulting tree:

- is optimal for the given reuse distribution, among all trees with L leaves;
- has the same key-generation cost as BXMSS with L leaves (any binary tree
  with L leaves has L − 1 internal nodes);
- needs no per-key prediction (one shape for every wallet) and no verifier change.

A tail floor stops over-fitting to the window (see the `reuse_shaped`
docstring). `scripts/window_sensitivity.py` trains on one window or chain and
evaluates on others. With the rotation option, dual-leaf addresses also rotate
the stateful leaf on registry ledgers.

The reuse-curve chart is data-independent. The strategy results need a real
reuse histogram (`docs/TRACES.md`). **Without one, no reuse result is claimed.**

## Architecture

```
pqc_bench/
  algorithms/      SignatureScheme interface, ECDSA + liboqs adapters, registry/groups
  benchmark.py     timing harness (self-test, warm-up, GC paused) -> BenchmarkResult
  stats.py         timing summaries
  model/
    schemes.py     SchemeProfile (from benchmark CSV, never hand-typed)
    workload.py    Workload from UTXO/account traces, or explicitly assumed
    ledger.py      LedgerModel -> TxFootprint
    capacity.py    ChainParams, Scenario, throughput/growth evaluation
    crossover.py   closed-form lower envelope over key-reuse fraction
    reuse.py       per-key reuse distribution model, stateful schemes, adaptive policies
    shrincs.py     SHRINCS draft-BIP sizes, FXMSS tree shapes, reuse-shaped (Huffman) trees
    migration.py   migration-time estimate
    scenarios.py   preset ledgers/chains (tagged protocol vs assumed)
  collect/
    bitcoin.py     raw-block parser (header, merkle and witness-commitment verified), per-key reuse, resumable
    ethereum.py    JSON-RPC sampler (nonce==0 new-key fraction, per-sender reuse)
    common.py      bounded-memory key counter, histogram/summary writers
    http.py        stdlib HTTP with retry/backoff
  storage.py  reporting.py  plotting.py  cli.py  config.py
tests/             70 unit + end-to-end tests
docs/TRACES.md     trace acquisition
```

## Resource budget

Designed for a 7 GB laptop (≈3.5 GB visible to WSL2). The full pipeline (12
schemes × 100 trials, model and charts) takes ~2.5 min with a **~165 MB** peak.
Almost all of that time is XMSS key generation (~0.5 s per key).
Chain traces are aggregated per month in BigQuery and downloaded as KB-sized
summaries. Raw traces, if used, are streamed in constant memory (enforced by a
test). Peak memory of each benchmark run is recorded in `environment.json`.
See `docs/TRACES.md`.

## Methodology notes and known limitations

- A correctness self-test runs before timing: the valid signature is accepted
  and a tampered message is rejected.
- Key generation is timed over N fresh key pairs, with liboqs context
  allocation kept out of the timed section. Signing is timed N times on one key.
  Each of those N signatures is then verified once. Each operation has a warm-up
  phase, and Python's garbage collector is paused during timing.
- **The timings run through Python.** Per-call overhead of a few µs inflates the
  fastest operations. Use a native harness for headline numbers.
- **The classical baseline uses libsecp256k1**, the library production Bitcoin
  nodes use. OpenSSL on secp256k1 is ~10× slower and is kept only as
  `ecdsa-secp256k1-openssl` for comparison. libsecp256k1 accepts only low-S
  signatures (BIP-62/146), and a test checks that behaviour.
- **The account chain is byte-budgeted.** Ethereum is gas-limited, so model
  calldata gas separately for Ethereum-specific claims.
- **PQ output commitments are not modelled.** These are 32-byte hashes in
  P2MR-style outputs, against 20 bytes in P2WPKH. Script and control-block
  bytes for P2MR spends are not modelled either; they can be set via
  `LedgerModel.auth_overhead_bytes`.
- **Security levels are not identical across schemes.** ML-DSA-44 is NIST level 2;
  the others are level 1. The multivariate candidates are less mature than
  lattice and hash-based schemes. XMSS/LMS have no NIST category under SP 800-208:
  the `_256` sets use 256-bit hashes, the `_192` sets 192-bit.
- **SHRINCS figures are taken from the draft BIP, not measured.** They come from
  github.com/SHRINCS/shrincs-bip (Aug 2026): pk 48 B, stateful size
  1 + 16 + ⌈min(64, d)/8⌉ + 514 + 16·d for a leaf at depth d (reproducing the
  spec's 548-4,619 B bounds, which a test checks), stateless 5,777 B. The earlier
  Delving-2025 formula, min(292 + 16q, 5,776) + 16 with a 16 B key, is kept as
  `legacy_shrincs_profile()` for sensitivity analysis only.
- **Stateful signing in the benchmark rotates keys** when a key's capacity runs
  out (untimed). Each signature is verified with the key that produced it.
- **The reuse model counts bytes only.** It ignores the extra signing cost of
  stateful schemes and the operational risk beyond the state-loss probability.
