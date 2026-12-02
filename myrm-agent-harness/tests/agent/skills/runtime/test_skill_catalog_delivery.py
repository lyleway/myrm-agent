"""Tests for bound skill catalog HumanMessage delivery."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage

from myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool import (
    build_skill_select_static_description,
    create_select_skill_tool,
)
from myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery import (
    build_bound_skills_block,
    ensure_skill_catalog_in_messages,
    strip_catalog_blocks,
)
from myrm_agent_harness.backends.skills.types import SkillMetadata


def _skill(name: str) -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description=f"{name} " + "detailed capability description " * 20,
        model_invocable=True,
        available=True,
    )


class _StubSkillBackend:
    async def get_skill_content(self, skill_name: str) -> str:
        return f"# {skill_name}\n"


def test_strip_catalog_blocks_removes_bound_skills_and_updates() -> None:
    raw = (
        '<bound_skills hash="old">\n<skills></skills>\n</bound_skills>\n\n'
        '<bound_skills_update hash="old2">\n<skills></skills>\n</bound_skills_update>\n\n'
        "hello"
    )
    assert strip_catalog_blocks(raw) == "hello"


def test_build_bound_skills_block_contains_skill_name() -> None:
    block = build_bound_skills_block([_skill("alpha_skill")])
    assert block.startswith('<bound_skills hash="')
    assert "alpha_skill" in block
    assert block.endswith("</bound_skills>")


def test_ensure_skill_catalog_injects_on_first_human_message() -> None:
    messages = [
        HumanMessage(content="first user turn"),
        AIMessage(content="assistant"),
        HumanMessage(content="second user turn"),
    ]
    ensure_skill_catalog_in_messages(messages, [_skill("alpha_skill")])

    first = messages[0]
    assert isinstance(first, HumanMessage)
    assert isinstance(first.content, str)
    assert first.content.startswith("<bound_skills")
    assert "alpha_skill" in first.content
    assert "first user turn" in first.content

    second = messages[2]
    assert isinstance(second, HumanMessage)
    assert second.content == "second user turn"


def test_ensure_skill_catalog_is_idempotent_on_reinject() -> None:
    messages = [HumanMessage(content="hello")]
    skills = [_skill("alpha_skill")]
    ensure_skill_catalog_in_messages(messages, skills)
    first_pass = messages[0].content
    ensure_skill_catalog_in_messages(messages, skills)
    second_pass = messages[0].content
    assert isinstance(first_pass, str)
    assert isinstance(second_pass, str)
    assert first_pass.count("<bound_skills") == 1
    assert second_pass.count("<bound_skills") == 1


def test_skill_select_input_accepts_named_skills_outside_the_inline_catalog() -> None:
    from myrm_agent_harness.agent._internals._agent_build import _weave_dynamic_schemas

    tool = create_select_skill_tool([_skill("alpha_skill")], _StubSkillBackend())  # type: ignore[arg-type]
    woven = _weave_dynamic_schemas([tool])[0]
    assert woven.args_schema is not None
    schema = woven.args_schema.model_json_schema()
    field_desc = schema["properties"]["skill_names"]["description"]
    assert "bound library" in field_desc
    assert "explicitly named bound skill" in field_desc


def test_skill_select_tool_description_is_static_without_embedded_xml() -> None:
    skills = [_skill("alpha_skill"), _skill("beta_skill")]
    tool = create_select_skill_tool(skills, _StubSkillBackend())  # type: ignore[arg-type]
    from myrm_agent_harness.agent._internals._agent_build import _weave_dynamic_schemas

    woven = _weave_dynamic_schemas([tool])
    description = woven[0].description or ""
    assert "<skills>" not in description
    assert "alpha_skill" not in description
    assert "<bound_skills>" in description
    assert "skill_search_tool" not in description
    assert "hidden_count" not in description
    assert description.rstrip() == build_skill_select_static_description().rstrip()


def test_skill_select_tool_description_unchanged_when_skill_bind_size_varies() -> None:
    from myrm_agent_harness.agent._internals._agent_build import _weave_dynamic_schemas

    many_skills = [_skill(f"skill_{idx}_skill") for idx in range(25)]
    sparse_tool = create_select_skill_tool(
        many_skills[:1],
        _StubSkillBackend(),  # type: ignore[arg-type]
    )
    dense_tool = create_select_skill_tool(
        many_skills,
        _StubSkillBackend(),  # type: ignore[arg-type]
    )
    sparse_woven = _weave_dynamic_schemas([sparse_tool])[0]
    dense_woven = _weave_dynamic_schemas([dense_tool])[0]
    assert sparse_woven.description == dense_woven.description


def test_metadata_summary_routing_rules_include_search_when_hidden() -> None:
    from myrm_agent_harness.agent.skills.runtime.catalog_summary import get_metadata_summary

    inline = get_metadata_summary([_skill("alpha_skill")])
    hidden = get_metadata_summary(
        [_skill("alpha_skill")], hidden_skill_names=["beta_skill", "gamma_skill", "delta_skill"]
    )
    assert "skill_search_tool" not in inline
    assert "skill_search_tool" in hidden


def test_routing_rules_keep_only_dynamic_catalog_hints() -> None:
    from myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool import (
        build_skill_select_static_description,
    )
    from myrm_agent_harness.agent.skills.runtime.catalog_summary import get_metadata_summary

    inline = get_metadata_summary([_skill("alpha_skill"), _skill("beta_skill")])
    assert "routing_rules" not in inline

    hidden_only = get_metadata_summary([], hidden_skill_names=["beta_skill", "gamma_skill"])
    assert "skill_search_tool" in hidden_only
    assert "ask the user which to use" not in hidden_only

    description = build_skill_select_static_description("en")
    assert "select multiple skills" in description
    assert "already-active tool" in description


def test_metadata_summary_all_hidden_still_emits_search_routing() -> None:
    from myrm_agent_harness.agent.skills.runtime.catalog_summary import get_metadata_summary

    summary = get_metadata_summary([], hidden_skill_names=[f"hidden_{idx:02d}_skill" for idx in range(25)])
    assert "routing_rules" in summary
    assert "skill_search_tool" in summary
    assert "No skills available" not in summary


def test_bound_skills_block_includes_hidden_count_attribute() -> None:
    block = build_bound_skills_block(
        [_skill("alpha_skill")],
        hidden_skill_names=[f"hidden_{idx}_skill" for idx in range(5)],
    )
    assert 'hidden_count="5"' in block


def test_empty_skills_strips_stale_catalog_without_reinject() -> None:
    stale = '<bound_skills hash="x">\n<skills></skills>\n</bound_skills>\n\nhello'
    messages = [HumanMessage(content=stale)]
    ensure_skill_catalog_in_messages(messages, [])

    first = messages[0]
    assert isinstance(first.content, str)
    assert "<bound_skills" not in first.content
    assert first.content == "hello"


def test_multimodal_first_human_message_prepends_catalog() -> None:
    messages = [
        HumanMessage(
            content=[
                {"type": "text", "text": "describe this image"},
                {
                    "type": "image_url",
                    "image_url": {"url": "https://example.com/x.png"},
                },
            ]
        )
    ]
    ensure_skill_catalog_in_messages(messages, [_skill("alpha_skill")])

    first = messages[0]
    assert isinstance(first.content, list)
    text_part = first.content[0]
    assert isinstance(text_part, dict)
    assert text_part["type"] == "text"
    text = text_part.get("text")
    assert isinstance(text, str)
    assert text.startswith("<bound_skills")
    assert "describe this image" in text


def test_image_only_multimodal_first_message_still_gets_the_catalog() -> None:
    messages = [
        HumanMessage(content=[{"type": "image_url", "image_url": {"url": "https://example.com/x.png"}}]),
    ]
    ensure_skill_catalog_in_messages(messages, [_skill("alpha_skill")])

    first = messages[0]
    assert isinstance(first.content, list)
    assert len(first.content) == 2
    head = first.content[0]
    assert isinstance(head, dict)
    assert head["type"] == "text"
    text = head.get("text")
    assert isinstance(text, str)
    assert text.startswith("<bound_skills")
    assert "alpha_skill" in text


def test_agent_switch_catalog_refresh_replaces_stale_block() -> None:
    stale = (
        '<bound_skills hash="agent-a">\n<skills><skill name="old_skill"/></skills>\n</bound_skills>\n\nfirst question'
    )
    messages = [HumanMessage(content=stale), HumanMessage(content="follow up")]
    ensure_skill_catalog_in_messages(messages, [_skill("new_skill")])

    first = messages[0]
    assert isinstance(first.content, str)
    assert "old_skill" not in first.content
    assert "new_skill" in first.content
    assert first.content.count("<bound_skills") == 1


def test_ensure_skill_catalog_sets_hidden_count_on_large_bind() -> None:
    many = [_skill(f"skill_{idx}_skill") for idx in range(25)]
    messages = [HumanMessage(content="question")]
    ensure_skill_catalog_in_messages(messages, many)

    first = messages[0]
    assert isinstance(first.content, str)
    assert 'hidden_count="' in first.content


def test_ensure_skill_catalog_no_ops_without_human_message() -> None:
    messages = [AIMessage(content="assistant only")]
    ensure_skill_catalog_in_messages(messages, [_skill("alpha_skill")])
    assert messages[0].content == "assistant only"


def test_ensure_skill_catalog_no_ops_on_empty_messages() -> None:
    messages: list[HumanMessage] = []
    ensure_skill_catalog_in_messages(messages, [_skill("alpha_skill")])
    assert messages == []


def test_resolve_catalog_display_skills_keeps_always_first_within_budget() -> None:
    from myrm_agent_harness.agent.skills.runtime.catalog_display import (
        resolve_catalog_display_skills,
    )

    skills = [
        SkillMetadata(
            name=f"skill_{idx}_skill",
            description="detailed capability description " * 20,
            model_invocable=True,
            available=True,
            always=(idx == 0),
        )
        for idx in range(25)
    ]
    resolution = resolve_catalog_display_skills(skills)
    assert resolution.display_skills[0].name == "skill_0_skill"
    assert 0 < len(resolution.display_skills) < len(skills)
    assert resolution.hidden_skill_count == len(skills) - len(resolution.display_skills)
    assert {skill.name for skill in resolution.hidden_skills} | {skill.name for skill in resolution.display_skills} == {
        skill.name for skill in skills
    }


def test_catalog_token_budget_caps_entries_without_count_cap() -> None:
    from myrm_agent_harness.agent.skills.runtime.catalog_display import (
        L1_CATALOG_MAX_TOKENS,
        resolve_catalog_display_skills,
    )
    from myrm_agent_harness.agent.skills.runtime.catalog_summary import L1_HIDDEN_NAMES_MAX_TOKENS, get_metadata_summary
    from myrm_agent_harness.utils.text_utils import get_token_count

    skills = [
        SkillMetadata(
            name=f"skill_{idx:03d}_skill",
            description="detailed capability description " * 20,
            model_invocable=True,
            available=True,
        )
        for idx in range(80)
    ]
    resolution = resolve_catalog_display_skills(skills)
    assert 0 < len(resolution.display_skills) < len(skills)
    assert resolution.hidden_skill_count > 0
    entries_only = get_metadata_summary(resolution.display_skills)
    assert get_token_count(entries_only) <= L1_CATALOG_MAX_TOKENS
    with_names = get_metadata_summary(
        resolution.display_skills,
        hidden_skill_names=[skill.name for skill in resolution.hidden_skills],
    )
    assert get_token_count(with_names) <= L1_CATALOG_MAX_TOKENS + L1_HIDDEN_NAMES_MAX_TOKENS


def test_hidden_skills_are_listed_by_name_next_to_the_routing_rules() -> None:
    from myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery import (
        render_bound_skills_catalog,
    )

    skills = [
        SkillMetadata(
            name=f"mcp_{idx:02d}_skill",
            description="detailed capability description " * 20,
            model_invocable=True,
            available=True,
            always=True,
        )
        for idx in range(25)
    ]
    rendered = render_bound_skills_catalog(skills)
    assert rendered is not None
    assert rendered.hidden_skill_count > 0
    names_line = next(line for line in rendered.xml.splitlines() if "<hidden_skill_names>" in line)
    assert "mcp_24_skill" in names_line
    assert "If the user names a skill" in rendered.xml


def test_resolve_catalog_display_skills_inlines_only_the_core_skill_of_a_config() -> None:
    from myrm_agent_harness.agent.skills.runtime.catalog_display import (
        resolve_catalog_display_skills,
    )

    core = SkillMetadata(
        storage_skill_id="core-id",
        name="core_skill",
        description="core",
        model_invocable=True,
        available=True,
    )
    other = SkillMetadata(
        storage_skill_id="other-id",
        name="other_skill",
        description="other",
        model_invocable=True,
        available=True,
    )
    resolution = resolve_catalog_display_skills(
        [core, other],
        skill_configs={"core-id": {"is_core": True}},
    )
    assert [skill.name for skill in resolution.display_skills] == ["core_skill"]
    assert resolution.hidden_skill_count == 1


def test_resolve_catalog_display_skills_filters_by_available_tools() -> None:
    from myrm_agent_harness.agent.skills.runtime.catalog_display import (
        resolve_catalog_display_skills,
    )

    gated = SkillMetadata(
        name="needs_web_skill",
        description="gated",
        model_invocable=True,
        available=True,
        requires_tools=["web_search_tool"],
    )
    plain = SkillMetadata(
        name="plain_skill",
        description="plain",
        model_invocable=True,
        available=True,
    )
    with_tools = resolve_catalog_display_skills(
        [gated, plain],
        available_tool_names=frozenset(["web_search_tool"]),
    )
    without_tools = resolve_catalog_display_skills(
        [gated, plain],
        available_tool_names=frozenset(),
    )
    assert {skill.name for skill in with_tools.filtered_skills} == {
        "needs_web_skill",
        "plain_skill",
    }
    assert {skill.name for skill in without_tools.filtered_skills} == {"plain_skill"}
