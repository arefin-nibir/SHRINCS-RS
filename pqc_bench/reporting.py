"""Plain-text tables for the console."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import groupby

from .benchmark import BenchmarkResult
from .model import CapacityResult, EnvelopeSegment, MigrationEstimate, ReuseReport


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [max([len(h), *(len(r[i]) for r in rows)]) for i, h in enumerate(headers)]

    def line(cells: Sequence[str]) -> str:
        return "  ".join(c.rjust(w) if i else c.ljust(w) for i, (c, w) in enumerate(zip(cells, widths)))

    return "\n".join([line(headers), line(["-" * w for w in widths]), *map(line, rows)])


def benchmark_table(results: Sequence[BenchmarkResult]) -> str:
    headers = ["Algorithm", "KeyGen µs", "Sign µs", "Verify µs", "Sig B", "PubKey B", "SecKey B"]
    rows = [
        [
            r.algorithm,
            f"{r.keygen.median_us:,.1f}",
            f"{r.sign.median_us:,.1f}",
            f"{r.verify.median_us:,.1f}",
            f"{r.signature_size_mean:,.0f}",
            f"{r.public_key_size:,}",
            f"{r.secret_key_size:,}",
        ]
        for r in results
    ]
    return _table(headers, rows) + "\n(times are medians)"


def capacity_tables(results: Sequence[CapacityResult]) -> str:
    headers = ["Algorithm", "Auth B/tx", "Units/tx", "Tx/block", "TPS", "Rel.", "Bound", "GB/yr", "State GB/yr"]
    out = []
    for _, group in groupby(results, key=lambda r: r.scenario.name):
        group = list(group)
        s = group[0].scenario
        w = s.workload
        out.append(
            f"[{s.name}] {s.ledger.name} | {s.chain.name} ({s.chain.source}) | "
            f"workload {w.name} ({w.source}): {w.signatures_per_tx:.2f} sig/tx, "
            f"{w.nonauth_bytes_per_tx:.0f} B non-auth, new-key fraction {w.new_key_fraction:.3f}"
        )
        rows = [
            [
                r.scheme.name,
                f"{r.fp.auth_bytes:,.0f}",
                f"{r.fp.capacity_units(s.ledger):,.0f}",
                f"{r.tx_per_block:,}",
                f"{r.tps:,.1f}",
                "n/a" if r.relative_tps is None else f"{r.relative_tps:.1%}",
                r.binding,
                f"{r.ledger_gb_per_year:,.1f}",
                f"{r.state_gb_per_year:,.1f}",
            ]
            for r in sorted(group, key=lambda r: -r.tx_per_block)
        ]
        out.append(_table(headers, rows))
    return "\n\n".join(out)


def envelope_table(segments: Sequence[EnvelopeSegment], state_weight: float) -> str:
    rows = [[f"{s.f_start:.4f} – {s.f_end:.4f}", s.algorithm, f"{s.cost_at_start:,.0f} → {s.cost_at_end:,.0f}"]
            for s in segments]
    return (f"Cheapest PQ scheme vs. new-key fraction f (state weight λ={state_weight:g})\n"
            + _table(["f range", "Winner", "Auth bytes/signature"], rows))


def migration_table(estimates: Sequence[MigrationEstimate]) -> str:
    rows = [[e.scenario, f"{e.outputs:,}", f"{e.block_share:.0%}", f"{e.units_per_output:,.1f}",
             f"{e.blocks:,.0f}", f"{e.days:,.1f}"] for e in estimates]
    return _table(["Scenario", "Outputs", "Block share", "Units/output", "Blocks", "Days"], rows)


def reuse_tables(report: ReuseReport) -> str:
    h = report.histogram
    head = (f"Reuse distribution {h.name} ({h.source}): {h.total_keys:,.0f} keys, {h.signatures:,.0f} signatures; "
            f"state-loss probability {report.p_loss:g}")
    out = [head]
    for policy in dict.fromkeys(r["policy"] for r in report.per_scheme):
        rows = sorted((r for r in report.per_scheme if r["policy"] == policy),
                      key=lambda r: (r["bytes_per_signature"] == "", r["bytes_per_signature"] or 0))
        duals = [r for r in rows if r["kind"] == "dual-leaf"]
        rows = [r for r in rows if r["kind"] != "dual-leaf"] + duals[:5]  # all plain schemes + 5 best dual-leaf
        out.append(f"\n[{policy}] bytes per signature over the whole distribution")
        out.append(_table(["Algorithm", "Kind", "B/sig", "Infeasible sig share", "Rotation"], [
            [str(r["algorithm"]), str(r["kind"]),
             "infeasible" if r["bytes_per_signature"] == "" else f"{r['bytes_per_signature']:,.1f}",
             f"{r['infeasible_signature_share']:.2%}", str(r["rotation_period"])] for r in rows]))
        strat = [s for s in report.strategies if s.policy == policy]
        single = next((s.bytes_per_signature for s in strat if s.strategy == "single"), None)
        out.append(_table(["Strategy", "Schemes", "B/sig", "vs best single", "Detail"], [
            [s.strategy, s.schemes, f"{s.bytes_per_signature:,.1f}",
             "" if not single else f"{s.bytes_per_signature / single - 1:+.1%}", s.detail] for s in strat]))
    return "\n".join(out)
