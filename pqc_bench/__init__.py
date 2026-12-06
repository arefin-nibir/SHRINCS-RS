"""Benchmark classical vs post-quantum signatures and model their blockchain impact.

Layers (each depends only on the ones above it):

    algorithms/   SignatureScheme adapters + registry (ECDSA, ML-DSA, Falcon, SPHINCS+)
    config        tunable parameters
    stats         timing summaries
    benchmark     timing harness            -> BenchmarkResult
    simulation    blockchain capacity model -> ChainImpact
    storage       CSV / JSON persistence
    reporting     console tables
    plotting      matplotlib charts
    cli           command-line orchestration
"""

__version__ = "2.0.0"
