"""The reports of the benchmark as the fixed-width tables a person reads.

[INPUT]
- .offline::OfflineReport (POS: the offline quick benchmark's report)
- .e2e::E2EReport, .stats::PairedDifference (POS: the end-to-end report and one paired difference with its interval)
- .drift::DriftReport (POS: the per-model calibration of the online wire samples)

[OUTPUT]
- table(): a fixed-width table
- render_offline(), render_e2e(), render_drift(): the text of each report

[POS]
Reading only: the JSON a report serialises to is the record and this is its summary, so no figure here is computed from
anything but the report it prints. A comparison whose interval excludes zero is marked, and an exploratory one says so:
a difference nobody designed the benchmark to test is a lead, not a finding.
"""

from __future__ import annotations

from collections.abc import Sequence

from tests.performance.ptc_bench.drift import DriftReport
from tests.performance.ptc_bench.e2e import E2EReport
from tests.performance.ptc_bench.offline import OfflineReport
from tests.performance.ptc_bench.stats import PairedDifference


def _pad(text: str, width: int, column: int) -> str:
    return text.ljust(width) if column == 0 else text.rjust(width)


def table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Rows of text columns: the first column left-aligned, the others right-aligned, trailing blanks removed."""
    lines = [list(headers), *([str(cell) for cell in row] for row in rows)]
    widths = [max(len(line[column]) for line in lines) for column in range(len(headers))]
    return "\n".join(
        "  ".join(
            _pad(text, width, column) for column, (text, width) in enumerate(zip(line, widths, strict=True))
        ).rstrip()
        for line in lines
    )


def _volumes(report: OfflineReport) -> str:
    rows = [
        (
            catalog.label,
            volume.arm,
            volume.direct_tools,
            volume.direct_schema_tokens,
            volume.ptc_servers,
            volume.l1_tokens,
            volume.per_call_tokens,
            volume.l2_tokens,
            f"{volume.l2_listed}/{volume.l2_signed}",
            volume.l3_tokens_mean,
        )
        for catalog in report.catalogs
        for volume in catalog.arms
    ]
    headers = (
        "catalog",
        "arm",
        "direct",
        "schema tok",
        "ptc",
        "L1 tok",
        "per call",
        "L2 tok",
        "L2 listed/signed",
        "L3 mean",
    )
    return table(headers, rows)


def _search(report: OfflineReport) -> str:
    rows = [
        (
            catalog.label,
            row.kind,
            row.queries,
            row.recall_at_1,
            row.recall_at_5,
            row.mrr,
            row.no_hit,
            row.latency_ms_p95,
        )
        for catalog in report.catalogs
        for row in catalog.search
        if row.style == "all"
    ]
    return table(("catalog", "query", "n", "recall@1", "recall@5", "MRR", "no hit", "p95 ms"), rows)


def _heldout(report: OfflineReport) -> str:
    held = report.heldout
    row = held.search
    return table(
        ("servers", "requests", "recall@1", "recall@5", "MRR", "no hit", "unserved requests answered"),
        [
            (
                held.skills,
                row.queries,
                row.recall_at_1,
                row.recall_at_5,
                row.mrr,
                row.no_hit,
                f"{held.false_hits}/{held.negatives}",
            )
        ],
    )


def render_offline(report: OfflineReport) -> str:
    openapi = report.openapi
    nested = [
        (kind, report.nested.l2_small[kind], report.nested.l2[kind], report.nested.l3[kind])
        for kind in sorted(report.nested.l2)
    ]
    floor = [
        (row.workload, row.leaves, "refused" if row.refused else "allowed", row.median_ms, row.p95_ms, row.max_ms)
        for row in report.floor.rows
    ]
    security = report.security
    security_line = (
        "== security matrix: skipped =="
        if security is None
        else f"== security matrix: {security.passed} passed, {security.failed} failed, {security.errors} errors, "
        f"{security.xfailed} known residuals, {security.xpassed} residuals now passing, {security.skipped} skipped; "
        f"bypasses {security.bypasses}; {security.seconds} s =="
    )
    return "\n".join(
        [
            f"python {report.meta['python']}  {report.meta['platform']}  tokenizer {report.meta['tokenizer']}",
            f"routing limits: {report.thresholds['pool_tokens']} direct tokens shared by every service, "
            f"none direct in a window of {report.thresholds['small_window_tokens']} or less",
            "== prompt volume per arm ==",
            _volumes(report),
            "== search over the PTC servers (arm only) ==",
            _search(report),
            "== search over a second catalog the synonym lexicon was not tuned to (Chinese requests) ==",
            _heldout(report),
            f"== OpenAPI: {openapi.operations} operations, {openapi.direct_schema_tokens} schema tokens, "
            f"budget {openapi.direct_budget}, production outcome: {openapi.production_outcome} ==",
            "== hidden parameters: share of facts a document shows ==",
            table(
                (
                    "fact kind",
                    f"in L2 ({report.nested.small_tools} tools)",
                    f"in L2 ({report.nested.tools} tools)",
                    "in L3",
                ),
                nested,
            ),
            f"== path floor: cost of one call (budget {report.floor.call_budget} units) ==",
            table(("workload", "leaves", "verdict", "median ms", "p95 ms", "max ms"), floor),
            security_line,
        ]
    )


def _difference(value: PairedDifference, digits: int) -> str:
    mark = " *" if value.excludes_zero else ""
    interval = value.interval
    return f"{value.mean:+.{digits}f} [{interval.low:+.{digits}f}, {interval.high:+.{digits}f}]{mark}"


def render_e2e(report: E2EReport) -> str:
    arms = [
        (
            summary.arm,
            summary.runs,
            f"{summary.successes}/{summary.runs}",
            f"{summary.success_rate.low:.3f} to {summary.success_rate.high:.3f}",
            f"{summary.total_cost:.4f}",
            f"{summary.total_seconds:.1f}",
        )
        for summary in report.arms
    ]
    comparisons = [
        (
            f"{result.candidate} vs {result.baseline}",
            "confirmatory" if result.confirmatory else "exploratory",
            _difference(result.success, 3),
            _difference(result.cost, 4),
            _difference(result.seconds, 1),
        )
        for result in report.comparisons
    ]
    return "\n".join(
        [
            f"{report.tasks} tasks x {report.repeats} repeats; * marks a 95% interval that excludes zero",
            "== arms ==",
            table(("arm", "runs", "passed", "Wilson 95%", "total cost", "total s"), arms),
            "== paired differences, candidate minus baseline, over tasks ==",
            table(("comparison", "kind", "success rate", "cost per run", "seconds per run"), comparisons),
        ]
    )


def render_drift(report: DriftReport) -> str:
    rows = [
        (
            f"{drift.model}{'' if drift.enough else ' *'}",
            drift.samples,
            drift.provider_per_local_p05,
            drift.provider_per_local_p50,
            drift.provider_per_local_p95,
            drift.tools_share_p50,
            drift.chars_per_provider_token_p50,
            drift.repeated_wires,
            drift.disagreeing_wires,
        )
        for drift in report.models
    ]
    headers = (
        "model",
        "samples",
        "p05",
        "p50",
        "p95",
        "tools share",
        "chars/token",
        "repeated wires",
        "counted differently",
    )
    return "\n".join(
        [
            f"provider prompt tokens per local o200k token; * fewer than {report.min_samples} samples, percentiles are anecdotes",
            table(headers, rows),
        ]
    )
