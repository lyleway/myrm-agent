"""Unit tests for SkillExecutor MCP config resolution in the skill set of its own agent.

[INPUT]
- myrm_agent_harness.agent.skills.mcp::executor (POS: PTC detection and MCP config lookup)
- myrm_agent_harness.agent.skills.mcp.skill_set::McpSkillSet (POS: the MCP skills one agent can call from a script)

[OUTPUT]
- Coverage of SkillExecutor.get_skill_mcp_config and detect_and_prepare, including that an executor sees its own
  agent's skills only, however many other agents (an MCP-less subagent, say) are built beside it.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.skills.mcp.executor import SkillExecutor
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS, McpSkillSet
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.code_execution import MCPConfigItem

_PTC_COMMAND = 'python3 -c "from skills.demo_skill import ping"'


def _executor(*skills: SkillMetadata) -> SkillExecutor:
    """The executor of an agent whose MCP skills are ``skills``."""
    return SkillExecutor(McpSkillSet.of(skills))


def _mcp_skill(name: str, config: list[dict[str, object]]) -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description=f"MCP skill {name}",
        mcp=MCPSkillData(server=name, tools=[], config=config),
    )


def _demo_config() -> list[dict[str, object]]:
    return [{"name": "demo", "type": "stdio", "command": "echo", "args": ["hi"]}]


_DEMO_ITEMS = [MCPConfigItem(name="demo", type="stdio", command="echo", args=["hi"])]


class TestGetSkillMcpConfig:
    def test_returns_config_items_of_an_mcp_skill_of_the_agent(self) -> None:
        assert _executor(_mcp_skill("demo_skill", _demo_config())).get_skill_mcp_config("demo_skill") == _DEMO_ITEMS

    def test_config_is_unaffected_by_the_skill_set_of_another_agent(self) -> None:
        """An MCP-less subagent's executor, built beside the parent's, leaves the parent's lookup as it was."""
        parent = _executor(_mcp_skill("demo_skill", _demo_config()))
        subagent = SkillExecutor(NO_MCP_SKILLS)

        assert subagent.get_skill_mcp_config("demo_skill") is None
        assert parent.get_skill_mcp_config("demo_skill") == _DEMO_ITEMS

    def test_same_named_skills_of_two_agents_keep_their_own_config(self) -> None:
        first = _executor(_mcp_skill("demo_skill", [{"name": "demo", "type": "stdio", "command": "first"}]))
        second = _executor(_mcp_skill("demo_skill", [{"name": "demo", "type": "stdio", "command": "second"}]))

        first_items = first.get_skill_mcp_config("demo_skill")
        second_items = second.get_skill_mcp_config("demo_skill")

        assert first_items is not None
        assert second_items is not None
        assert first_items[0].command == "first"
        assert second_items[0].command == "second"

    def test_unknown_skill_has_no_config(self) -> None:
        assert _executor().get_skill_mcp_config("missing_skill") is None

    def test_storage_skill_has_no_mcp_config(self) -> None:
        storage_skill = SkillMetadata(
            name="user_skill",
            description="Storage skill",
            storage_skill_id="skill_user",
            storage_path="/skills/user",
        )

        assert _executor(storage_skill).get_skill_mcp_config("user_skill") is None

    def test_mcp_skill_without_config_has_no_config(self) -> None:
        assert _executor(_mcp_skill("empty_skill", [])).get_skill_mcp_config("empty_skill") is None


class TestDetectAndPrepare:
    def test_returns_the_config_of_the_imported_mcp_skill(self) -> None:
        executor = _executor(_mcp_skill("demo_skill", _demo_config()))

        assert executor.detect_and_prepare(_PTC_COMMAND) == (True, _DEMO_ITEMS)

    def test_detects_a_ptc_import_of_a_skill_the_agent_does_not_have(self) -> None:
        assert _executor().detect_and_prepare(_PTC_COMMAND) == (True, None)

    def test_command_without_ptc_import_is_not_a_skill_call(self) -> None:
        assert _executor().detect_and_prepare('python3 -c "print(1)"') == (False, None)


class TestDetectPtcImportForms:
    """Every static import form must route into PTC, not just ``from x import y``."""

    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            ("from skills.demo_skill import ping", (True, "demo_skill")),
            ("from demo_skill import ping", (True, "demo_skill")),
            ("import skills.demo_skill", (True, "demo_skill")),
            ("import skills.demo_skill as s", (True, "demo_skill")),
            ("from skills.demo_skill import ping as p", (True, "demo_skill")),
            ("from skills.demo_skill.sub import helper", (True, "demo_skill")),
            ("import importlib\nm = importlib.import_module('skills.demo_skill')", (True, "demo_skill")),
            ("m = __import__('skills.demo_skill')", (True, "demo_skill")),
            ("from tools.notify import notify", (True, "__builtin__")),
            ("import tools.notify", (True, "__builtin__")),
            ("print('no imports here')", (False, None)),
            ("import json\nimport os", (False, None)),
        ],
    )
    def test_ast_detection_matrix(self, code: str, expected: tuple[bool, str | None]) -> None:
        assert _executor()._detect_ptc_in_code(code) == expected

    def test_unparseable_code_falls_back_to_regex(self) -> None:
        """Truncated scripts still route via the regex fallback."""
        code = "from skills.demo_skill import ping\nif x =="  # SyntaxError
        assert _executor()._detect_ptc_in_code(code) == (True, "demo_skill")

    def test_dynamic_module_name_is_not_guessed(self) -> None:
        """A computed module name cannot be resolved statically; stay non-PTC."""
        code = "import importlib\nname = 'skills.' + 'demo' + '_skill'\nimportlib.import_module(name)"
        assert _executor()._detect_ptc_in_code(code) == (False, None)
