"""Command-line entry point: ``python -m pqc_bench <command>``.

Commands
--------
list    show registered algorithms and whether this machine supports them
bench   time keygen/sign/verify          -> results/benchmark_results.csv
model   ledger-aware trace-driven model  -> results/model_*.csv
plot    charts                           -> results/charts/*.png
all     bench + model + plot  (default)
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import fields, replace
from pathlib import Path

from . import algorithms
from .algorithms import UnsupportedAlgorithmError
from .benchmark import BenchmarkResult, run_benchmark
from .config import BenchmarkConfig, OutputPaths
from .model import (
    NAIVE,
    REGISTER,
    REVEAL,
    CostProfile,
    SchemeProfile,
    Scenario,
    account_workloads_from_trace,
    analyse,
    attach_fallback,
    build_scenarios,
    cost_curve,
    dual_leaf_profiles,
    from_scheme,
    load_histogram,
    load_profiles,
    run_model,
    spec_profiles,
    utxo_workloads_from_trace,
)
from .reporting import benchmark_table, capacity_tables, envelope_table, migration_table, reuse_tables
from .storage import write_environment, write_rows

DEFAULT_BASELINE = "ECDSA-secp256k1"


# ------------------------------------------------------------------ commands

def cmd_list(_: argparse.Namespace, __: OutputPaths) -> int:
    for key in algorithms.available_keys():
        scheme = algorithms.create(key)
        try:
            status = scheme.describe()
        except UnsupportedAlgorithmError as exc:
            status = f"UNAVAILABLE - {exc}"
        print(f"{key:<18} {status}")
    print("\ngroups: " + ", ".join(f"{g} = {' '.join(k)}" for g, k in algorithms.GROUPS.items()))
    return 0


def cmd_bench(args: argparse.Namespace, paths: OutputPaths) -> int:
    cfg = BenchmarkConfig(trials=args.trials, warmup=args.warmup)
    results: list[BenchmarkResult] = []
    for key in algorithms.expand(args.algorithms):
        scheme = algorithms.create(key)
        try:
            print(f"Benchmarking {scheme.describe()}  [{cfg.trials} trials, {cfg.warmup} warm-up]")
            results.append(run_benchmark(scheme, cfg))
        except UnsupportedAlgorithmError as exc:
            print(f"  skipped {key}: {exc}", file=sys.stderr)

    if not results:
        print("No algorithm could be benchmarked.", file=sys.stderr)
        return 1

    print("\n" + benchmark_table(results))
    write_rows(paths.benchmark_csv, (r.to_row() for r in results))
    write_environment(
        paths.metadata_json,
        {r.algorithm: r.implementation for r in results},
        {"benchmark_config": {"trials": cfg.trials, "warmup": cfg.warmup, "message": cfg.message.decode()}},
    )
    print(f"\nSaved {paths.benchmark_csv} and {paths.metadata_json}")
    return 0


def _scenarios(args: argparse.Namespace) -> list[Scenario]:
    utxo = utxo_workloads_from_trace(args.utxo_trace) if args.utxo_trace else []
    account = account_workloads_from_trace(args.account_trace) if args.account_trace else []
    if args.new_key_fraction is not None:
        f = args.new_key_fraction
        account = [replace(w.with_new_key_fraction(f), source=f"{w.source}; f assumed={f:g}")
                   for w in account or [NAIVE]]
    scenarios = build_scenarios(utxo, account)
    if args.verify_cores or args.validation_budget is not None:
        scenarios = [
            replace(s, chain=replace(
                s.chain,
                verify_cores=args.verify_cores or s.chain.verify_cores,
                validation_budget_s=args.validation_budget if args.validation_budget is not None
                else s.chain.validation_budget_s,
            ))
            for s in scenarios
        ]
    return scenarios


def cmd_model(args: argparse.Namespace, paths: OutputPaths) -> int:
    profiles = load_profiles(paths.benchmark_csv)
    if not any(p.name == args.baseline for p in profiles):
        print(f"warning: baseline {args.baseline!r} not in benchmark results; relative TPS left blank",
              file=sys.stderr)
    report = run_model(profiles, _scenarios(args), args.baseline, args.state_weight,
                       args.migrate_outputs, args.block_share)

    print(capacity_tables(report.capacity))
    for weight, segments in report.envelopes.items():
        if segments:
            print("\n" + envelope_table(segments, weight))
    if report.migration:
        print("\nMigration of exposed outputs\n" + migration_table(report.migration))

    write_rows(paths.model_capacity_csv, (r.to_row() for r in report.capacity))
    saved = [paths.model_capacity_csv]
    envelope_rows = [
        {"state_weight": w, "f_start": round(s.f_start, 6), "f_end": round(s.f_end, 6), "winner": s.algorithm,
         "auth_bytes_at_start": round(s.cost_at_start, 2), "auth_bytes_at_end": round(s.cost_at_end, 2)}
        for w, segs in report.envelopes.items() for s in segs
    ]
    if envelope_rows:  # empty when no post-quantum scheme was benchmarked
        write_rows(paths.model_crossover_csv, envelope_rows)
        write_rows(paths.model_sweep_csv, report.sweep)
        saved += [paths.model_crossover_csv, paths.model_sweep_csv]
    else:
        for stale in (paths.model_crossover_csv, paths.model_sweep_csv):
            stale.unlink(missing_ok=True)
    if report.migration:
        write_rows(paths.model_migration_csv, (m.to_row() for m in report.migration))
        saved.append(paths.model_migration_csv)
    saved += _reuse_model(args, paths, profiles)
    print("\nSaved " + ", ".join(map(str, saved)))
    return 0


def _cost_profiles(profiles: Sequence[SchemeProfile], portfolio: str = "all") -> list[CostProfile]:
    """Quantum-safe measured schemes + spec-only stateful schemes; fixed-stateful
    schemes get the measured SLH-DSA/SPHINCS+-128s as their stateless fallback leaf.

    portfolio "conservative" drops NIST on-ramp candidates (MAYO, SNOVA, UOV), whose
    cryptanalysis is less mature, to test whether conclusions survive without them.
    """
    cost = [from_scheme(p) for p in profiles if p.quantum_safe] + spec_profiles()
    if portfolio == "conservative":
        cost = [c for c in cost if not c.onramp_candidate]
    fallback = next((c for c in cost if c.name.endswith("SHA2-128s")), None)
    return attach_fallback(cost, fallback)


def _reuse_model(args: argparse.Namespace, paths: OutputPaths, profiles: Sequence[SchemeProfile]) -> list[Path]:
    cost = _cost_profiles(profiles, args.portfolio)
    if not cost:
        return []
    duals = dual_leaf_profiles(cost)
    # chart only the two most relevant constructions to keep it readable
    shown = [d for d in duals if d.primary.growth and d.secondary.name in ("Falcon-512", "SNOVA-24-5-4")]
    curve = [row for policy in (REVEAL, REGISTER) for row in cost_curve([*cost, *shown], policy)]
    write_rows(paths.reuse_curve_csv, curve)
    saved = [paths.reuse_curve_csv]
    if not args.reuse_hist:
        return saved

    hist = load_histogram(args.reuse_hist)
    reports = [analyse(cost, hist, p_loss, duals=duals) for p_loss in args.state_loss]
    for r in reports:
        print("\n" + reuse_tables(r))
    write_rows(paths.reuse_schemes_csv, (row for r in reports for row in r.per_scheme))
    write_rows(paths.reuse_strategies_csv, (
        {"histogram": r.histogram.name, "histogram_source": r.histogram.source, "p_loss": r.p_loss,
         "policy": s.policy, "strategy": s.strategy, "schemes": s.schemes,
         "bytes_per_signature": round(s.bytes_per_signature, 2), "detail": s.detail}
        for r in reports for s in r.strategies))
    write_rows(paths.reuse_buckets_csv, (dict(row, p_loss=r.p_loss) for r in reports for row in r.per_bucket))
    return saved + [paths.reuse_schemes_csv, paths.reuse_strategies_csv, paths.reuse_buckets_csv]


def cmd_collect(args: argparse.Namespace, _: OutputPaths) -> int:
    if args.chain == "btc":
        from .collect import bitcoin

        files = bitcoin.collect(args.blocks, args.data_dir, api=args.endpoint or bitcoin.DEFAULT_API,
                                end_height=args.end, checkpoints=args.checkpoints)
    else:
        from .collect import ethereum

        files = ethereum.collect(args.blocks, args.data_dir, rpc=args.endpoint or ethereum.DEFAULT_RPC,
                                 end_block=args.end, checkpoints=args.checkpoints)
    print("Saved " + ", ".join(map(str, files)))
    return 0


def cmd_plot(_: argparse.Namespace, paths: OutputPaths) -> int:
    from .plotting import plot_all  # matplotlib is only needed for this step

    for p in plot_all(paths.benchmark_csv, paths.charts_dir, paths.model_capacity_csv,
                      paths.model_sweep_csv, paths.model_crossover_csv, paths.reuse_curve_csv):
        print(f"Saved {p}")
    return 0


def cmd_all(args: argparse.Namespace, paths: OutputPaths) -> int:
    for title, step in (("BENCHMARK", cmd_bench), ("LEDGER MODEL", cmd_model), ("CHARTS", cmd_plot)):
        print(f"\n===== {title} =====")
        if rc := step(args, paths):
            return rc
    return 0


# -------------------------------------------------------------------- parser

def _fraction(text: str) -> float:
    value = float(text)
    if not 0.0 <= value <= 1.0:
        raise argparse.ArgumentTypeError("must be within [0, 1]")
    return value


def build_parser() -> argparse.ArgumentParser:
    bench_defaults = {f.name: f.default for f in fields(BenchmarkConfig)}

    parser = argparse.ArgumentParser(prog="pqc_bench", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", type=Path, default=OutputPaths().root, help="results directory (default: results)")

    bench_opts = argparse.ArgumentParser(add_help=False)
    bench_opts.add_argument("-n", "--trials", type=int, default=bench_defaults["trials"])
    bench_opts.add_argument("-w", "--warmup", type=int, default=bench_defaults["warmup"])
    bench_opts.add_argument("-a", "--algorithms", nargs="+", default=list(algorithms.DEFAULT_ALGORITHMS),
                            metavar="ALG", help="algorithm keys or groups (core, all); see 'list'")

    model_opts = argparse.ArgumentParser(add_help=False)
    model_opts.add_argument("--baseline", default=DEFAULT_BASELINE, help="algorithm name for relative TPS")
    model_opts.add_argument("--utxo-trace", type=Path, help="CSV: input_count,total_bytes,auth_bytes")
    model_opts.add_argument("--account-trace", type=Path, help="CSV: nonce|sender,total_bytes,auth_bytes")
    model_opts.add_argument("--new-key-fraction", type=_fraction,
                            help="override (assume) the account workload's new-key fraction")
    model_opts.add_argument("--state-weight", type=float, nargs="+", default=[0.0], metavar="LAMBDA",
                            help="price of a state byte relative to a history byte (crossover analysis)")
    model_opts.add_argument("--verify-cores", type=int, help="cores available for signature verification")
    model_opts.add_argument("--validation-budget", type=float, metavar="SECONDS",
                            help="max signature-validation time per block (default: block interval)")
    model_opts.add_argument("--migrate-outputs", type=int, metavar="N",
                            help="estimate time to migrate N exposed outputs (UTXO scenarios)")
    model_opts.add_argument("--block-share", type=_fraction, default=0.1,
                            help="share of each block used by migration traffic (default 0.1)")
    model_opts.add_argument("--reuse-hist", type=Path,
                            help="CSV uses,keys: per-key reuse distribution (see docs/TRACES.md)")
    model_opts.add_argument("--state-loss", type=_fraction, nargs="+", default=[0.0], metavar="P",
                            help="probability a stateful key loses its state (fallback signing)")
    model_opts.add_argument("--portfolio", choices=("all", "conservative"), default="all",
                            help="'conservative' excludes NIST on-ramp candidates from the reuse analysis")

    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list", parents=[common], help="show algorithms").set_defaults(func=cmd_list)
    sub.add_parser("bench", parents=[common, bench_opts], help="run timing benchmark").set_defaults(func=cmd_bench)
    sub.add_parser("model", parents=[common, model_opts], help="ledger model").set_defaults(func=cmd_model)
    sub.add_parser("plot", parents=[common], help="draw charts").set_defaults(func=cmd_plot)
    collect = sub.add_parser("collect", parents=[common], help="sample real chain data from public APIs")
    collect.add_argument("chain", choices=("btc", "eth"))
    collect.add_argument("--blocks", type=int, required=True, help="number of consecutive blocks to sample")
    collect.add_argument("--end", type=int, help="last block height (default: a finalised block near the tip)")
    collect.add_argument("--endpoint", help="Esplora API base (btc) or JSON-RPC URL (eth)")
    collect.add_argument("--data-dir", type=Path, default=Path("data"))
    collect.add_argument("--checkpoints", type=int, nargs="+", default=[], metavar="N",
                         help="also snapshot after N blocks (windows ending at the same block) -> DATA_DIR/<N>blk/")
    collect.set_defaults(func=cmd_collect)
    sub.add_parser("all", parents=[common, bench_opts, model_opts], help="full pipeline").set_defaults(func=cmd_all)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv.insert(0, "all")  # bare invocation / options only -> whole pipeline
    args = parser.parse_args(argv)
    try:
        return args.func(args, OutputPaths(root=args.out))
    except (FileNotFoundError, KeyError, ValueError, OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
