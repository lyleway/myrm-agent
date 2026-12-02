"""The run's path zones reach the MCP IPC server of a script (PTC repair roadmap R6).

The server judges every path a script's call names against the zones of the run that started it. The zones travel from
the run's security configuration through the bash tool and the executor to ``CallerScope``; they are not read from a
context variable at the server, because the server's handler runs in a task that cannot see the calling run's context.
"""

from __future__ import annotations

import contextvars
import logging
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.meta_tools.bash._executor.executor import BashExecutionError, BashExecutor
from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import create_bash_code_execute_tool
from myrm_agent_harness.agent.middlewares._session_context import EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY
from myrm_agent_harness.agent.security.types import PathPolicy, SecurityConfig
from myrm_agent_harness.utils.errors import ToolError

_TOOL_MODULE = "myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool"


def _zone_policy() -> PathPolicy:
    return PathPolicy(forbidden_paths=frozenset({"/zone"}))


async def _run_tool(context: dict[str, object]) -> MagicMock:
    """Run the bash tool once over *context*, and return the executor the tool built."""
    bash_executor = MagicMock()
    bash_executor.execute = AsyncMock(side_effect=BashExecutionError("stop here", phase="execution"))
    with ExitStack() as stack:
        stack.enter_context(patch(f"{_TOOL_MODULE}.extract_context_from_runnable_config", return_value=context))
        stack.enter_context(
            patch("myrm_agent_harness.toolkits.code_execution.executors.base.get_executor", return_value=MagicMock())
        )
        stack.enter_context(
            patch(
                "myrm_agent_harness.agent.meta_tools.bash._executor.executor.BashExecutor", return_value=bash_executor
            )
        )
        stack.enter_context(
            patch(
                "myrm_agent_harness.agent.skills.mcp.notify_registry.session_scope",
                return_value=AsyncMock(
                    __aenter__=AsyncMock(return_value=None), __aexit__=AsyncMock(return_value=False)
                ),
            )
        )
        tool = create_bash_code_execute_tool()
        with pytest.raises(ToolError):
            await tool.ainvoke({"command": "ls", "reason": "plumbing"})
    return bash_executor


class TestBashTool:
    async def test_the_tool_hands_the_runs_path_policy_to_the_executor(self) -> None:
        policy = _zone_policy()
        context = {"session_id": "s", EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY: SecurityConfig(path_policy=policy)}

        executor = await _run_tool(context)

        executor.set_path_policy.assert_called_once_with(policy)

    @pytest.mark.parametrize("held", [None, "not a config", {"path_policy": "x"}])
    async def test_a_context_without_a_security_configuration_hands_over_nothing(self, held: object) -> None:
        context: dict[str, object] = {"session_id": "s"}
        if held is not None:
            context[EFFECTIVE_SECURITY_CONFIG_CONTEXT_KEY] = held

        executor = await _run_tool(context)

        executor.set_path_policy.assert_not_called()


class TestExecutorScope:
    def test_the_scope_carries_the_policy_the_tool_set_even_when_built_in_a_fresh_context(self) -> None:
        """The acceptance of R6: the policy is the run's own where no context variable of the run is visible."""
        executor = BashExecutor(MagicMock(), enable_skill_execution=False)
        policy = _zone_policy()
        executor.set_path_policy(policy)

        scope = contextvars.Context().run(executor._caller_scope, "s1", "/ws")

        assert scope.path_policy is policy
        assert (scope.session_id, scope.workspace_root) == ("s1", "/ws")

    def test_without_a_policy_the_scope_falls_back_to_the_default_zones_and_says_so(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        executor = BashExecutor(MagicMock(), enable_skill_execution=False)

        with caplog.at_level(logging.WARNING):
            scope = executor._caller_scope("s1", "/ws")

        assert scope.path_policy == PathPolicy()
        assert "No path policy reached the bash tool" in caplog.text

    def test_a_policy_that_was_set_is_not_warned_about(self, caplog: pytest.LogCaptureFixture) -> None:
        executor = BashExecutor(MagicMock(), enable_skill_execution=False)
        executor.set_path_policy(_zone_policy())

        with caplog.at_level(logging.WARNING):
            executor._caller_scope("s1", "/ws")

        assert caplog.text == ""
