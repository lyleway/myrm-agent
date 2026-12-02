"""Hidden-parameter coverage: how much of a nested schema the L2 and L3 documents show a model.

[INPUT]
- .catalog::build_nested_tools, FactKind (POS: tools whose parameters, nested fields, items, enums and examples are unique tokens)
- .arms::Arm (POS: the arm switch of the benchmark process)
- .volumes::measure_arm (POS: routing a set of MCP servers as an arm says)
- .sources::stdio_fleet (POS: real MCP servers over stdio)
- agent.skills.mcp.core_generator::mcp_skill_generator (POS: the L2 and L3 documents of an MCP skill)

[OUTPUT]
- NestedCoverage, measure_nested(): the share of each kind of schema fact that appears in the SKILL.md body (of a small and of a large server) and in the tool's own document

[POS]
A model can only pass what it can read. Each parameter, parameter description, nested field, array item property, enum member and example of the
nested set is a token found nowhere else, so a document either shows it or does not, whatever format shows it. Half of the
set nests three levels deep, which the MCP pipeline flattens into dotted names; the other half nests one level and stays
nested. The section reports the documents the production generators write; it fixes nothing and is the baseline a better
rendering is read against. The SKILL.md of a server is rendered on a budget ladder that gives up the fields of objects
and arrays first, so the same facts are read at two server sizes: one small enough for the richest rung and one that
is not.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.agent.skills.mcp.core_generator import mcp_skill_generator
from tests.performance.ptc_bench.arms import Arm
from tests.performance.ptc_bench.catalog import FactKind, NestedTool, build_nested_tools
from tests.performance.ptc_bench.sources import stdio_fleet
from tests.performance.ptc_bench.volumes import measure_arm


@dataclass(frozen=True, slots=True)
class NestedCoverage:
    tools: int  # size of the large server
    l2: dict[str, float]  # fact kind -> share shown in the large server's SKILL.md body
    l3: dict[str, float]  # fact kind -> share shown in the tool's own document
    small_tools: int  # size of the small server
    l2_small: dict[str, float]  # fact kind -> share shown in the small server's SKILL.md body


async def _coverage(workdir: Path, nested: Sequence[NestedTool]) -> tuple[dict[str, float], dict[str, float]]:
    """The share of each fact kind in the server's SKILL.md body and in the tools' own documents."""
    workdir.mkdir()
    async with stdio_fleet({"nested-set": [item.tool for item in nested]}, workdir) as configs:
        routed = await measure_arm(Arm.ONLY, configs)
    (skill,) = routed.skills
    body = mcp_skill_generator.generate_skill_content(skill)
    totals: Counter[FactKind] = Counter()
    in_l2: Counter[FactKind] = Counter()
    in_l3: Counter[FactKind] = Counter()
    for item in nested:
        document = mcp_skill_generator.generate_tool_doc(skill, item.tool.name)
        for fact in item.facts:
            totals[fact.kind] += 1
            in_l2[fact.kind] += fact.token in body
            in_l3[fact.kind] += fact.token in document
    return (
        {kind: round(in_l2[kind] / total, 3) for kind, total in totals.items()},
        {kind: round(in_l3[kind] / total, 3) for kind, total in totals.items()},
    )


async def measure_nested(workdir: Path, *, count: int = 40, small_count: int = 5) -> NestedCoverage:
    large = build_nested_tools(count)
    small = build_nested_tools(small_count)
    l2, l3 = await _coverage(workdir / "large", large)
    l2_small, _ = await _coverage(workdir / "small", small)
    return NestedCoverage(tools=len(large), l2=l2, l3=l3, small_tools=len(small), l2_small=l2_small)
