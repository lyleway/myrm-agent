"""The scope the IPC server of an inline script starts with.

[INPUT]
- myrm_agent_harness.agent.meta_tools.bash._executor.executor::BashExecutor (POS: builds the scope of the IPC server an execution starts)
- myrm_agent_harness.agent.middlewares.approval.script_reading::read_script (POS: the approval stage's reading of the same script, which the server's tool set must agree with)
- myrm_agent_harness.agent.skills.mcp.skill_set::McpSkillSet (POS: the MCP skills of the agent the executor belongs to)
- myrm_agent_harness.core.context_vars (POS: the tool call id of the running call, and the calls a person approved)
- tests.support.ptc_script_tool (POS: serves a tool under a skill name, writes the script that calls it)
- tests.support.floor_hits::script_read_count (POS: how many inline scripts the bash tool has counted as read or unread)

[OUTPUT]
- Tests of the tool set the scope fixes from the script's code, of the count of scripts read and unread, and of the
  skills, approval and call id the scope carries.

[POS]
The server enforces the scope it is given and the script cannot restate it, so this is where the approval stage's
reading of the script and a person's approval reach the gates that run per call.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from unittest.mock import MagicMock, patch

from myrm_agent_harness.agent.meta_tools.bash._executor.executor import BashExecutor
from myrm_agent_harness.agent.middlewares.approval.script_reading import read_script
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, IPCEndpoint
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS, McpSkillSet, active_mcp_skills, mcp_skills_var
from myrm_agent_harness.core.context_vars import (
    approve_script_call,
    approved_script_calls_var,
    current_tool_call_id_var,
    scoped_value,
)
from myrm_agent_harness.core.security.tool_registry import SafetyMetadata
from tests.support.floor_hits import script_read_count
from tests.support.ptc_script_tool import connected_script_tool, mcp_skill, script_calling

_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)
_PREPARE = "myrm_agent_harness.agent.meta_tools.bash._executor.prepare_mixin"


def _executor(skills: McpSkillSet = NO_MCP_SKILLS) -> BashExecutor:
    return BashExecutor(MagicMock(), enable_skill_execution=False, mcp_skills=skills)


class TestTheToolsTheCodeNames:
    def test_they_are_the_prefixed_names_the_approval_stage_resolved(self) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}) as tool:
            names = _executor(active_mcp_skills())._script_tools(script_calling("mcp_demo_skill", "list_items"))

        assert names == frozenset({tool})

    def test_an_import_alone_names_a_tool(self) -> None:
        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}) as called,
            connected_script_tool("mcp_other_skill", "other", "search", _RECORD, {}) as imported,
        ):
            names = _executor(active_mcp_skills())._script_tools(
                "from skills.mcp_demo_skill import _list_items\nfrom skills.mcp_other_skill import _search\n_list_items()\n"
            )

        assert names == frozenset({called, imported})

    def test_the_whitespace_around_the_command_does_not_change_the_reading(self) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}) as tool:
            names = _executor(active_mcp_skills())._script_tools(
                f"\n  {script_calling('mcp_demo_skill', 'list_items')}  \n"
            )

        assert names == frozenset({tool})

    def test_a_program_the_host_cannot_read_whole_names_no_set_so_the_server_cannot_limit_it(self) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            names = _executor(active_mcp_skills())._script_tools(
                "import os\nfrom skills.mcp_demo_skill import _list_items\nos.system('id')"
            )

        assert names is None

    def test_a_skill_nobody_answers_to_names_no_tool(self) -> None:
        assert _executor()._script_tools(script_calling("mcp_ghost_skill", "haunt")) == frozenset()

    def test_a_skill_of_another_agent_names_no_tool(self) -> None:
        """The reading resolves in the executor's own skills: what another agent serves under that name is not here."""
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            names = _executor()._script_tools(script_calling("mcp_demo_skill", "list_items"))

        assert names == frozenset()


class TestEveryScriptThatIsRunIsCounted:
    """``ptc_script_reads_total``: the ratio of unread scripts is what decides whether the reader's vocabulary grows."""

    @staticmethod
    def _counts() -> tuple[float, float]:
        return script_read_count("read"), script_read_count("unread")

    def test_a_script_the_host_read_and_one_it_could_not_read_are_counted_apart(self) -> None:
        read, unread = self._counts()

        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            executor = _executor(active_mcp_skills())
            executor._script_tools(script_calling("mcp_demo_skill", "list_items"))
            after_read = self._counts()
            executor._script_tools("import os\nfrom skills.mcp_demo_skill import _list_items\nos.system('id')")
            after_unread = self._counts()

        assert after_read == (read + 1, unread)
        assert after_unread == (read + 1, unread + 1)

    def test_a_script_that_reaches_a_skill_nobody_serves_was_still_read(self) -> None:
        read, unread = self._counts()

        _executor()._script_tools(script_calling("mcp_ghost_skill", "haunt"))

        assert self._counts() == (read + 1, unread)


def _heredoc(source: str) -> str:
    return f"python3 - <<'PY'\n{source}PY"


class TestAStarImport:
    """``from skills.<x> import *`` names the tools the code reads, in the skills of the agent that runs it."""

    _STAR = "from skills.mcp_demo_skill import *\nlist_items(limit=1)\n"

    @staticmethod
    def _skills() -> McpSkillSet:
        return McpSkillSet.of(
            [mcp_skill("mcp_demo_skill", "demo", ["mcp__demo__list_items", "mcp__demo__create_charge"])]
        )

    def test_it_names_the_tools_the_code_reads_and_not_the_rest_of_the_skill(self) -> None:
        names = _executor(self._skills())._script_tools(_heredoc(self._STAR))

        assert names == frozenset({"mcp__demo__list_items"})

    def test_the_approval_stage_and_the_server_limit_the_script_to_the_same_tools(self) -> None:
        skills = self._skills()
        command = _heredoc(self._STAR + "create_charge(amount=5)\n")

        with scoped_value(mcp_skills_var, skills):
            reading = read_script("bash_code_execute_tool", {"command": command})

        assert reading is not None
        assert reading.spends
        assert frozenset(reading.tools) == _executor(skills)._script_tools(command)

    def test_a_skill_the_agent_does_not_serve_leaves_the_script_unread(self) -> None:
        assert _executor()._script_tools(_heredoc(self._STAR)) is None


class TestTheScopeOfARun:
    def test_it_carries_the_skills_of_the_agent_the_executor_belongs_to(self) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            served = active_mcp_skills()

        assert _executor(served)._caller_scope("s1", "/ws").mcp_skills is served
        assert _executor()._caller_scope("s1", "/ws").mcp_skills is NO_MCP_SKILLS

    def test_it_carries_the_id_of_the_call_that_runs_the_script(self) -> None:
        token = current_tool_call_id_var.set("bash-7")
        try:
            scope = _executor()._caller_scope("s1", "/ws")
        finally:
            current_tool_call_id_var.reset(token)

        assert scope.tool_call_id == "bash-7"

    def test_it_says_a_person_approved_the_script_only_when_one_did(self) -> None:
        executor = _executor()
        with scoped_value(approved_script_calls_var, set()):
            token = current_tool_call_id_var.set("bash-7")
            try:
                before = executor._caller_scope("s1", "/ws").script_approved
                approve_script_call("bash-7")
                after = executor._caller_scope("s1", "/ws").script_approved
                current_tool_call_id_var.set("bash-8")
                other_call = executor._caller_scope("s1", "/ws").script_approved
            finally:
                current_tool_call_id_var.reset(token)

        assert (before, after, other_call) == (False, True, False)

    def test_a_run_nobody_approved_anything_in_has_no_approval(self) -> None:
        token = current_tool_call_id_var.set("bash-7")
        try:
            scope = _executor()._caller_scope("s1", "/ws")
        finally:
            current_tool_call_id_var.reset(token)

        assert scope.script_approved is False


@asynccontextmanager
async def _serving(scopes: list[CallerScope]) -> AsyncIterator[None]:
    endpoint = IPCEndpoint(socket_path="/tmp/e.sock", tcp_port=0, auth_token="tok", trace_nonce="nonce-1")

    @asynccontextmanager
    async def fake_endpoint(scope: CallerScope) -> AsyncIterator[IPCEndpoint]:
        scopes.append(scope)
        yield endpoint

    with patch(f"{_PREPARE}.mcp_ipc_endpoint", fake_endpoint):
        yield


def _skill_executor(*, saved: bool) -> MagicMock:
    skill_executor = MagicMock()
    skill_executor.detect_skill_in_command.return_value = (not saved, None if saved else "demo")
    skill_executor.detect_skill_in_script.return_value = (True, "demo")
    prepared = MagicMock(prepared_code="x", user_code="x", mcp_config=[MagicMock()])
    skill_executor.prepare_for_execution.return_value = prepared
    skill_executor.prepare_script_for_execution.return_value = prepared
    return skill_executor


class TestTheServerOfAnExecution:
    async def test_an_inline_script_starts_a_server_limited_to_the_tools_its_code_names(self) -> None:
        scopes: list[CallerScope] = []
        command = script_calling("mcp_demo_skill", "list_items")
        read, unread = script_read_count("read"), script_read_count("unread")

        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}) as tool:
            executor = _executor(active_mcp_skills())
            executor._enable_skill_execution = True
            executor._skill_executor = _skill_executor(saved=False)
            async with _serving(scopes), AsyncExitStack() as stack:
                await executor._prepare_execution(command, executor._caller_scope("s1", "/ws"), stack)

        (scope,) = scopes
        assert (script_read_count("read"), script_read_count("unread")) == (read + 1, unread), "counted once"
        assert scope.script_tools == frozenset({tool})
        assert scope.script_file is False
        assert scope.mcp_skills is executor._mcp_skills

    async def test_a_saved_script_starts_a_server_that_refuses_every_tool_and_names_no_set(self) -> None:
        executor = _executor()
        executor._enable_skill_execution = True
        executor._skill_executor = _skill_executor(saved=True)
        scopes: list[CallerScope] = []
        counts = (script_read_count("read"), script_read_count("unread"))

        with patch(f"{_PREPARE}.resolve_saved_script", return_value=MagicMock(source="import x")):
            async with _serving(scopes), AsyncExitStack() as stack:
                await executor._prepare_execution("python3 probe.py", executor._caller_scope("s1", "/ws"), stack)

        (scope,) = scopes
        assert (script_read_count("read"), script_read_count("unread")) == counts, "a saved script is never read"
        assert scope.script_file is True
        assert scope.script_tools is None

    async def test_an_unreadable_inline_script_starts_a_server_with_no_set_and_no_approval(self) -> None:
        executor = _executor()
        executor._enable_skill_execution = True
        executor._skill_executor = _skill_executor(saved=False)
        scopes: list[CallerScope] = []
        read, unread = script_read_count("read"), script_read_count("unread")

        with scoped_value(approved_script_calls_var, set()):
            token = current_tool_call_id_var.set("bash-7")
            try:
                async with _serving(scopes), AsyncExitStack() as stack:
                    await executor._prepare_execution(
                        "import os\nos.system('id')", executor._caller_scope("s1", "/ws"), stack
                    )
            finally:
                current_tool_call_id_var.reset(token)

        (scope,) = scopes
        assert (script_read_count("read"), script_read_count("unread")) == (read, unread + 1)
        assert scope.script_tools is None
        assert scope.script_approved is False
