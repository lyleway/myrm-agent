"""The agent editor's built-in tool costs are the tools' own measured size, for every toggle and both languages."""

from __future__ import annotations

import pytest
from myrm_agent_harness.agent.tool_management.tool_catalog import BUILTIN_TOOL_ID_TO_GROUP
from myrm_agent_harness.core.security.tool_registry import TOOL_GROUP_MAP
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens

from app.services.agent.builtin_specs import builtin_tool_wire_cost
from app.services.agent.builtin_specs.builtin_tool_ids import (
    AGENT_BASELINE_BUILTIN_TOOLS,
    BUILTIN_TOOL_ID_SET,
    TOGGLABLE_BUILTIN_TOOL_IDS,
)
from app.services.agent.builtin_specs.builtin_tool_wire_cost import BUILTIN_TOOL_TOKENS, toggle_tool_costs
from tests.support.builtin_tool_probes import LANGUAGES, Language, build_toggle_tools

# Tools of a toggle's group the chat agent does not mount through that toggle: web fetch is agent baseline, and the
# worker kanban tools are bound only for a task-bound run.
_NOT_MOUNTED_BY_TOGGLE = {
    "web_search": {"web_fetch_tool"},
    "kanban": {"kanban_show", "kanban_complete", "kanban_block", "kanban_heartbeat", "kanban_comment", "kanban_attach"},
}


def test_every_toggle_has_a_cost_and_the_baseline_has_none() -> None:
    assert set(BUILTIN_TOOL_TOKENS) == set(TOGGLABLE_BUILTIN_TOOL_IDS)
    assert set(BUILTIN_TOOL_TOKENS).isdisjoint(AGENT_BASELINE_BUILTIN_TOOLS)
    assert set(BUILTIN_TOOL_TOKENS) | set(AGENT_BASELINE_BUILTIN_TOOLS) == BUILTIN_TOOL_ID_SET
    assert all(set(costs) == set(LANGUAGES) for costs in BUILTIN_TOOL_TOKENS.values())


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("toggle_id", TOGGLABLE_BUILTIN_TOOL_IDS)
def test_cost_is_the_measured_size_of_the_mounted_tools(toggle_id: str, language: Language) -> None:
    measured = estimate_tools_schema_tokens(build_toggle_tools(toggle_id, language))

    assert BUILTIN_TOOL_TOKENS[toggle_id][language] == measured, (
        f'{toggle_id} ({language}) now measures {measured} tokens: set "{toggle_id}": {{"{language}": {measured}}} '
        "in BUILTIN_TOOL_TOKENS"
    )


@pytest.mark.parametrize("toggle_id", sorted(BUILTIN_TOOL_ID_TO_GROUP))
def test_measured_tools_are_the_toggles_group_less_what_it_does_not_mount(toggle_id: str) -> None:
    mounted = {tool.name for tool in build_toggle_tools(toggle_id, "en")}
    group = TOOL_GROUP_MAP[BUILTIN_TOOL_ID_TO_GROUP[toggle_id]]

    assert mounted == group - _NOT_MOUNTED_BY_TOGGLE.get(toggle_id, set())


@pytest.mark.parametrize(
    ("toggle_id", "tool_name"), [("skill_market", "skill_market_tool"), ("skill_manage", "skill_manage_tool")]
)
def test_toggles_without_a_tool_group_mount_their_one_tool(toggle_id: str, tool_name: str) -> None:
    assert {tool.name for tool in build_toggle_tools(toggle_id, "en")} == {tool_name}


def test_costs_follow_the_session_language() -> None:
    en = {cost.toggle_id: cost.tokens for cost in toggle_tool_costs(["cron", "memory"], "en")}
    zh = {cost.toggle_id: cost.tokens for cost in toggle_tool_costs(["cron", "memory"], "zh-CN")}

    assert en == {"cron": BUILTIN_TOOL_TOKENS["cron"]["en"], "memory": BUILTIN_TOOL_TOKENS["memory"]["en"]}
    assert zh == {"cron": BUILTIN_TOOL_TOKENS["cron"]["zh"], "memory": BUILTIN_TOOL_TOKENS["memory"]["zh"]}
    assert en != zh


@pytest.mark.parametrize("locale", [None, "", "fr", "en-US"])
def test_a_language_without_a_translation_is_priced_in_english(locale: str | None) -> None:
    (cost,) = toggle_tool_costs(["cron"], locale)

    assert cost.tokens == BUILTIN_TOOL_TOKENS["cron"]["en"]


def test_traditional_chinese_is_priced_as_chinese() -> None:
    (cost,) = toggle_tool_costs(["cron"], "zh-TW")

    assert cost.tokens == BUILTIN_TOOL_TOKENS["cron"]["zh"]


def test_costs_list_the_largest_toggle_first_and_count_each_toggle_once() -> None:
    costs = toggle_tool_costs(["planning", "browser", "planning", "memory"], "en")

    assert [cost.toggle_id for cost in costs] == ["browser", "memory", "planning"]


@pytest.mark.parametrize("requested", [["tts", "planning"], ["planning", "tts"]])
def test_toggles_of_equal_cost_are_listed_by_id_whatever_the_request_order(
    monkeypatch: pytest.MonkeyPatch, requested: list[str]
) -> None:
    tied = {"tts": {"en": 100, "zh": 100}, "planning": {"en": 100, "zh": 100}}
    monkeypatch.setattr(builtin_tool_wire_cost, "BUILTIN_TOOL_TOKENS", tied)

    assert [cost.toggle_id for cost in toggle_tool_costs(requested, "en")] == ["planning", "tts"]


def test_baseline_ids_and_an_empty_selection_cost_nothing() -> None:
    assert toggle_tool_costs(["file_ops", "code_execute"], "en") == []
    assert toggle_tool_costs([], "en") == []
