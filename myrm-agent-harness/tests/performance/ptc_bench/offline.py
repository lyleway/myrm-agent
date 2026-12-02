"""The offline quick benchmark: zero cost, deterministic workload, one report.

[INPUT]
- .catalog::build_catalog, build_queries (POS: the deterministic tool surface and its queries)
- .sources::stdio_fleet (POS: real MCP servers over stdio)
- .volumes::measure_arm, measure_openapi, routing_thresholds (POS: per-arm prompt volume and the OpenAPI outcome)
- .search_probe::measure_search, measure_heldout, .nested_probe::measure_nested, .floor_probe::measure_floor, .security_probe::run_security_suites (POS: the other sections)

[OUTPUT]
- OfflineReport, CatalogReport, FloorReport: the typed report, ``dataclasses.asdict`` makes it JSON
- run_offline(): measure every section

[POS]
Everything here runs on this machine with no model and no network: child-process MCP servers, the production routing and
generators, the production search engine and the red-line suites. Counts and sizes are exact and repeat; times are what this
machine did. The report is the baseline the later roadmap cards are measured against, so it states its workload next to its
numbers and changes nothing.
"""

from __future__ import annotations

import platform
import sys
import tempfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.agent.security.path_floor import CALL_BUDGET
from myrm_agent_harness.utils.text_utils import PLANNING_ENCODING
from tests.performance.ptc_bench.arms import Arm
from tests.performance.ptc_bench.catalog import ToolSpec, build_catalog, build_queries
from tests.performance.ptc_bench.floor_probe import FloorRow, measure_floor
from tests.performance.ptc_bench.nested_probe import NestedCoverage, measure_nested
from tests.performance.ptc_bench.search_probe import HeldoutSearch, SearchRow, measure_heldout, measure_search
from tests.performance.ptc_bench.security_probe import SecurityReport, run_security_suites
from tests.performance.ptc_bench.sources import stdio_fleet
from tests.performance.ptc_bench.volumes import (
    ArmVolume,
    OpenApiVolume,
    measure_arm,
    measure_openapi,
    routing_thresholds,
)

MULTI_SERVER_SIZES = (100, 300, 800)
ONE_SERVER_SIZES = (20, 160, 400, 600, 800)
OPENAPI_OPERATIONS = 300
NESTED_TOOLS_PER_SHAPE = 40


@dataclass(frozen=True, slots=True)
class CatalogReport:
    label: str
    servers: int
    tools: int
    arms: tuple[ArmVolume, ...]
    search: tuple[SearchRow, ...]  # only for catalogs of several servers: one server has nothing to choose between


@dataclass(frozen=True, slots=True)
class FloorReport:
    call_budget: int
    rows: tuple[FloorRow, ...]


@dataclass(frozen=True, slots=True)
class OfflineReport:
    meta: dict[str, str]
    thresholds: dict[str, int]
    catalogs: tuple[CatalogReport, ...]
    openapi: OpenApiVolume
    nested: NestedCoverage
    heldout: HeldoutSearch
    floor: FloorReport
    security: SecurityReport | None


def _by_server(specs: Sequence[ToolSpec]) -> dict[str, list[ToolSpec]]:
    groups: dict[str, list[ToolSpec]] = defaultdict(list)
    for spec in specs:
        groups[spec.server].append(spec)
    return dict(groups)


async def _measure_catalog(
    label: str, groups: Mapping[str, Sequence[ToolSpec]], workdir: Path, *, search: bool
) -> CatalogReport:
    directory = workdir / label
    directory.mkdir()
    async with stdio_fleet(groups, directory) as configs:
        routed = {arm: await measure_arm(arm, configs) for arm in Arm}
    rows: tuple[SearchRow, ...] = ()
    if search:
        every = [spec for specs in groups.values() for spec in specs]
        rows = tuple(measure_search(routed[Arm.ONLY].skills, build_queries(every)))
    return CatalogReport(
        label=label,
        servers=len(groups),
        tools=sum(len(specs) for specs in groups.values()),
        arms=tuple(routed[arm].volume for arm in Arm),
        search=rows,
    )


async def run_offline(
    *,
    security: bool = True,
    multi_server_sizes: Sequence[int] = MULTI_SERVER_SIZES,
    one_server_sizes: Sequence[int] = ONE_SERVER_SIZES,
    openapi_operations: int = OPENAPI_OPERATIONS,
    nested_tools: int = NESTED_TOOLS_PER_SHAPE,
) -> OfflineReport:
    """Measure every section. ``security=False`` skips the red-line suites (a pytest run must not start another)."""
    with tempfile.TemporaryDirectory(prefix="ptc_bench_") as scratch:
        workdir = Path(scratch)
        catalogs = [
            await _measure_catalog(f"one_server_{size}", {"ptc-bench": build_catalog(size)}, workdir, search=False)
            for size in one_server_sizes
        ]
        catalogs += [
            await _measure_catalog(f"ten_servers_{size}", _by_server(build_catalog(size)), workdir, search=True)
            for size in multi_server_sizes
        ]
        (workdir / "nested").mkdir()
        nested = await measure_nested(workdir / "nested", count=nested_tools)
    return OfflineReport(
        meta={"python": sys.version.split()[0], "platform": platform.platform(), "tokenizer": PLANNING_ENCODING},
        thresholds=routing_thresholds(),
        catalogs=tuple(catalogs),
        openapi=await measure_openapi(openapi_operations),
        nested=nested,
        heldout=measure_heldout(),
        floor=FloorReport(call_budget=CALL_BUDGET, rows=tuple(measure_floor())),
        security=run_security_suites() if security else None,
    )
