"""The L2 tool section gives up one kind of detail per rung and keeps a signature per tool for as long as it can."""

from __future__ import annotations

import re

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.strategies.mcp_strategy import MCPFileSystemStrategy
from myrm_agent_harness.agent.skills.mcp.core_generator import mcp_skill_generator
from myrm_agent_harness.agent.skills.mcp.doc_rendering import (
    INDEX_NOTE_TOKENS,
    L2_NAMES_MAX_TOKENS,
    L2_SIGNATURE_MAX_TOKENS,
    SIGNATURE_TIERS,
    SIGNATURE_TOKENS_PER_TOOL,
    SignatureTier,
    Tier,
    ToolSectionBudget,
    build_tool_section,
    render_tool_tier,
    tier_note,
)
from myrm_agent_harness.agent.skills.mcp.tool_name_utils import build_tool_name_map
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.utils.text_utils import get_token_count

_DESCRIPTION = "Query records and return the matches."
_ALL_TIERS: tuple[Tier, ...] = (*SIGNATURE_TIERS, "names")


def _schemas(count: int) -> dict[str, dict[str, object]]:
    return {
        f"tool_{i:04d}": {
            "description": _DESCRIPTION,
            "inputSchema": {
                "properties": {
                    "id": {"type": "string"},
                    "filter": {
                        "type": "object",
                        "properties": {"status": {"type": "string"}, "owner": {"type": "string"}},
                    },
                    "limit": {"type": "integer"},
                },
                "required": ["id"],
            },
        }
        for i in range(count)
    }


def _tokens(schemas: dict[str, dict[str, object]], tier: SignatureTier) -> int:
    tools = list(schemas)
    text = render_tool_tier(tools, schemas, build_tool_name_map(tools), "mcp_x_skill", tier)
    return get_token_count(text)


def _meta(schemas: dict[str, dict[str, object]]) -> SkillMetadata:
    mcp = MCPSkillData(server="ladder", tools=list(schemas), config=[], tool_schemas=schemas)
    return SkillMetadata(name="mcp_ladder_skill", description="d", mcp=mcp)


class TestRungs:
    @pytest.fixture
    def lines(self) -> dict[str, str]:
        schemas = _schemas(3)
        tools = list(schemas)
        name_map = build_tool_name_map(tools)
        return {
            tier: render_tool_tier(tools, schemas, name_map, "mcp_x_skill", tier).splitlines()[0]
            for tier in SIGNATURE_TIERS
        }

    def test_full_shows_the_fields_of_objects_with_the_description(self, lines: dict[str, str]) -> None:
        assert lines["full"] == (
            f"- tool_0000(*, id:string, filter?:object{{status?:string,owner?:string}}, limit?:integer) — {_DESCRIPTION}"
        )

    def test_flat_gives_up_the_fields_first(self, lines: dict[str, str]) -> None:
        assert lines["flat"] == f"- tool_0000(*, id:string, filter?:object, limit?:integer) — {_DESCRIPTION}"

    def test_required_gives_up_the_optional_parameters_next(self, lines: dict[str, str]) -> None:
        assert lines["required"] == f"- tool_0000(*, id:string, …) — {_DESCRIPTION}"

    def test_compact_gives_up_the_descriptions(self, lines: dict[str, str]) -> None:
        assert lines["compact"] == "- tool_0000(*, id:string, …)"

    def test_slim_gives_up_the_types(self, lines: dict[str, str]) -> None:
        assert lines["slim"] == "- tool_0000(*, id, …)"

    def test_every_rung_is_cheaper_than_the_one_before(self) -> None:
        sizes = [_tokens(_schemas(40), tier) for tier in SIGNATURE_TIERS]
        assert sizes == sorted(sizes, reverse=True) and len(set(sizes)) == len(sizes)

    def test_every_rung_lists_every_tool_once(self) -> None:
        schemas = _schemas(25)
        tools = list(schemas)
        name_map = build_tool_name_map(tools)
        for tier in SIGNATURE_TIERS:
            text = render_tool_tier(tools, schemas, name_map, "mcp_x_skill", tier)
            assert [line.split("(")[0] for line in text.splitlines()] == [f"- {name}" for name in tools], tier


class TestChoice:
    def test_the_richest_rung_that_fits_is_chosen(self) -> None:
        schemas = _schemas(40)
        tools = list(schemas)
        for tier in SIGNATURE_TIERS:
            budget = ToolSectionBudget(signatures=_tokens(schemas, tier), names=0)
            assert build_tool_section(tools, schemas, "mcp_x_skill", budget)[1] == tier

    def test_one_token_less_drops_to_the_next_rung(self) -> None:
        schemas = _schemas(40)
        tools = list(schemas)
        chosen = [
            build_tool_section(tools, schemas, "mcp_x_skill", ToolSectionBudget(_tokens(schemas, tier) - 1, 0))[1]
            for tier in SIGNATURE_TIERS
        ]
        assert chosen == [*SIGNATURE_TIERS[1:], "names"]

    def test_the_fields_of_objects_go_before_any_optional_parameter(self) -> None:
        schemas = _schemas(40)
        text, tier = build_tool_section(
            list(schemas), schemas, "mcp_x_skill", ToolSectionBudget(_tokens(schemas, "full") - 1, 0)
        )
        assert tier == "flat"
        assert "limit?:integer" in text and "filter?:object," in text and "{" not in text

    def test_optional_parameters_go_before_descriptions(self) -> None:
        schemas = _schemas(40)
        text, tier = build_tool_section(
            list(schemas), schemas, "mcp_x_skill", ToolSectionBudget(_tokens(schemas, "flat") - 1, 0)
        )
        assert tier == "required" and _DESCRIPTION in text and "limit?" not in text

    def test_descriptions_go_before_the_types_of_required_parameters(self) -> None:
        schemas = _schemas(40)
        text, tier = build_tool_section(
            list(schemas), schemas, "mcp_x_skill", ToolSectionBudget(_tokens(schemas, "required") - 1, 0)
        )
        assert tier == "compact" and _DESCRIPTION not in text and "id:string" in text

    def test_below_the_slim_rung_only_names_remain(self) -> None:
        schemas = _schemas(40)
        budget = ToolSectionBudget(_tokens(schemas, "slim") - 1, 10_000)
        text, tier = build_tool_section(list(schemas), schemas, "mcp_x_skill", budget)
        assert tier == "names" and "(" not in text and text.count("- tool_") == 40


class TestLongLines:
    @staticmethod
    def _group(index: int) -> dict[str, object]:
        fields = {f"{name}_field": {"type": "string"} for name in ("alpha", "beta", "gamma", "delta")}
        return {"type": "object", "properties": fields, "description": f"group {index}"}

    def test_a_full_line_over_its_budget_loses_its_fields_and_keeps_its_parameters(self) -> None:
        schemas = _schemas(2)
        groups = {f"group_{i}": self._group(i) for i in range(8)}
        schemas["tool_0000"]["inputSchema"] = {"properties": {**groups, "id": {"type": "string"}}, "required": ["id"]}
        tools = list(schemas)
        text = render_tool_tier(tools, schemas, build_tool_name_map(tools), "mcp_x_skill", "full")
        crowded_line, other_line = text.splitlines()
        assert get_token_count(crowded_line) <= SIGNATURE_TOKENS_PER_TOOL
        assert "{" not in crowded_line and all(f"group_{i}?:object" in crowded_line for i in range(8))
        assert "object{status?:string,owner?:string}" in other_line  # a neighbour keeps its fields

    def test_a_line_that_is_too_long_even_flat_points_to_the_doc(self) -> None:
        schemas = _schemas(1)
        properties = {f"parameter_{i:03d}_with_long_name": {"type": "string"} for i in range(60)}
        schemas["tool_0000"]["inputSchema"] = {"properties": properties, "required": list(properties)}
        tools = list(schemas)
        for tier in SIGNATURE_TIERS:
            line = render_tool_tier(tools, schemas, build_tool_name_map(tools), "mcp_x_skill", tier)
            if tier == "slim":
                continue
            assert line.startswith("- tool_0000(…)") and "/mcp/mcp_x_skill/tool_0000.md" in line, tier

    def test_a_signature_tier_without_descriptions_does_not_invent_one(self) -> None:
        schemas = _schemas(1)
        properties = {f"parameter_{i:03d}_with_long_name": {"type": "string"} for i in range(60)}
        schemas["tool_0000"]["inputSchema"] = {"properties": properties, "required": list(properties)}
        tools = list(schemas)
        line = render_tool_tier(tools, schemas, build_tool_name_map(tools), "mcp_x_skill", "compact")
        assert line == "- tool_0000(…)（参数见 /mcp/mcp_x_skill/tool_0000.md）"


class TestTierNotes:
    @pytest.mark.parametrize("tier", _ALL_TIERS)
    def test_a_note_fits_the_reserve_with_the_longest_skill_name(self, tier: Tier) -> None:
        note = tier_note(tier, 99_999, "mcp_" + "x" * 200 + "_skill")
        assert get_token_count(note) <= INDEX_NOTE_TOKENS

    def test_only_the_richest_rung_needs_no_note(self) -> None:
        assert tier_note("full", 10, "s") == ""
        assert all(tier_note(tier, 10, "s") for tier in _ALL_TIERS[1:])

    def test_the_notes_name_what_the_rung_left_out(self) -> None:
        assert "fields" in tier_note("flat", 10, "s")
        assert "optional" in tier_note("required", 10, "s")
        assert "without descriptions" in tier_note("compact", 10, "s")
        assert "names of the required parameters" in tier_note("slim", 10, "s")
        assert "only names are listed" in tier_note("names", 10, "s") and "10 tools" in tier_note("names", 10, "s")


class TestGeneratedBody:
    @pytest.mark.parametrize("count", [40, 300, 600, 1_000])
    def test_the_body_carries_the_note_of_its_rung_and_stays_under_its_ceiling(self, count: int) -> None:
        schemas = _schemas(count)
        body = mcp_skill_generator.generate_skill_content(_meta(schemas))
        noted = [tier for tier in _ALL_TIERS[1:] if tier_note(tier, count, "mcp_ladder_skill") in body]
        chosen = noted or ["full"]  # the richest rung needs no note
        assert len(chosen) == 1 and (chosen == ["full"]) == (count == 40)
        ceiling = L2_NAMES_MAX_TOKENS if chosen == ["names"] else L2_SIGNATURE_MAX_TOKENS
        assert get_token_count(body) <= ceiling

    def test_a_bigger_server_never_gets_a_richer_rung(self) -> None:
        order = {tier: rank for rank, tier in enumerate(_ALL_TIERS)}
        ranks = []
        for count in (20, 100, 200, 400, 800, 1_600):
            schemas = _schemas(count)
            body = mcp_skill_generator.generate_skill_content(_meta(schemas))
            notes = [tier for tier in order if tier != "full" and tier_note(tier, count, "mcp_ladder_skill") in body]
            ranks.append(order[notes[0]] if notes else 0)
        assert ranks == sorted(ranks)

    def test_a_server_that_outgrows_the_old_ladder_still_lists_a_signature_per_tool(self) -> None:
        count = 400
        schemas = _schemas(count)
        body = mcp_skill_generator.generate_skill_content(_meta(schemas))
        lines = [line for line in body.splitlines() if line.startswith("- tool_")]
        assert len(lines) == count and all("(*, id" in line for line in lines)
        assert "only names are listed" not in body

    async def test_the_names_tier_points_at_the_first_tool_it_left_out(self) -> None:
        meta = _meta(_schemas(1_500))
        body = mcp_skill_generator.generate_skill_content(meta)
        listed = [line[2:] for line in body.splitlines() if line.startswith("- tool_")]
        pointer = re.search(r"`(/mcp/mcp_ladder_skill):(\d+)-`", body)
        assert pointer is not None and int(pointer.group(2)) == len(listed) + 1
        entries = await MCPFileSystemStrategy([meta]).list_directory(pointer.group(1))
        names = [name.removesuffix(".md") for name, _, _ in entries]
        assert names[: len(listed)] == listed  # the skill directory lists the tools in the order of this section
        assert f"[{len(names) - len(listed)} more tools not shown" in body
