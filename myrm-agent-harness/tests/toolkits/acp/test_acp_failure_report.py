"""A delegation that failed: what the model is told the agent got done before it failed, and when the task runs again."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import Unpack

import pytest

from myrm_agent_harness.toolkits.acp.acp_agent_tools import create_invoke_acp_agent_tool
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeEvent
from tests.toolkits.acp._delegate_pool import TurnOptions, config, make_pool
from tests.toolkits.acp._scripted_pool import FINISH, ScriptedPool, calls, fails, says
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("workspace")
_TOOL_LOGGER = "myrm_agent_harness.toolkits.acp.acp_agent_tools"
_CRASH = fails(AcpErrorCode.PROCESS_CRASHED, "agent exited", retryable=True)
_WORKSPACE_WARNING = "may have changed the workspace"


async def _delegate(pool: ScriptedPool) -> str:
    tool = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
    return str(await tool.ainvoke({"agent_name": "claude", "task": "refactor the parser", "mode": "persistent"}))


def _records(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.getMessage().startswith(event)]


class TestWhatTheModelIsTold:
    @pytest.mark.parametrize(
        ("code", "reason"),
        [
            (AcpErrorCode.RATE_LIMITED, "slow down"),
            (AcpErrorCode.UNKNOWN, "API Error: 503 Service Unavailable"),
            (AcpErrorCode.TIMEOUT, "Agent 'claude' timed out after 600s"),
        ],
        ids=["rate-limit", "server-error", "timeout"],
    )
    async def test_a_failure_after_work_hands_the_model_the_facts_and_starts_the_agent_once(
        self, code: AcpErrorCode, reason: str
    ) -> None:
        pool = ScriptedPool([says("lexer done. "), calls(), calls(), calls(), fails(code, reason, retryable=True)])

        lines = (await _delegate(pool)).splitlines()

        assert lines[0].startswith(f"[error] Delegation to 'claude' failed ({code}) after ")
        assert lines[0].endswith(f"s and 3 tool calls: {reason}")
        assert _WORKSPACE_WARNING in lines[1]
        assert lines[2:] == ["", "Output before the failure:", "lexer done."]
        assert pool.starts == 1

    async def test_a_failure_before_anything_happened_is_one_line(self) -> None:
        pool = ScriptedPool([fails(AcpErrorCode.RATE_LIMITED, "slow down", retryable=True)])

        assert await _delegate(pool) == "[error] Delegation to 'claude' failed: rate_limited: slow down"
        assert pool.starts == 1

    async def test_output_that_is_only_whitespace_counts_as_no_output(self) -> None:
        pool = ScriptedPool([says(" \n "), fails(AcpErrorCode.UNKNOWN, "boom", retryable=False)])

        assert await _delegate(pool) == "[error] Delegation to 'claude' failed: unknown: boom"

    async def test_tool_calls_without_output_warn_about_the_workspace_and_have_no_output_section(self) -> None:
        pool = ScriptedPool([calls("edit"), fails(AcpErrorCode.RATE_LIMITED, "slow down", retryable=True)])

        lines = (await _delegate(pool)).splitlines()

        assert lines[0].endswith("s and 1 tool call: slow down")
        assert len(lines) == 2
        assert _WORKSPACE_WARNING in lines[1]

    async def test_output_without_tool_calls_is_handed_back_without_the_workspace_warning(self) -> None:
        pool = ScriptedPool([says("half an answer"), fails(AcpErrorCode.RATE_LIMITED, "slow down", retryable=True)])

        lines = (await _delegate(pool)).splitlines()

        assert lines[0].endswith("s and 0 tool calls: slow down")
        assert lines[1:] == ["", "Output before the failure:", "half an answer"]

    async def test_the_output_is_cut_at_the_agents_response_limit(self) -> None:
        failure = fails(AcpErrorCode.RATE_LIMITED, "slow down", retryable=True)
        pool = ScriptedPool([says("z" * 500), calls(), failure], max_response_chars=100)

        receipt = await _delegate(pool)

        assert receipt.count("z") == 100
        assert receipt.endswith("[truncated — response exceeded limit]")


class TestWhenTheTaskRunsAgain:
    async def test_a_crash_before_any_tool_call_runs_the_task_once_more(self) -> None:
        pool = ScriptedPool([says("starting"), _CRASH], [says("recovered"), FINISH])

        result = await _delegate(pool)

        assert "recovered" in result
        assert "[error]" not in result
        assert pool.starts == 2

    async def test_a_task_that_crashes_every_time_is_run_twice_and_then_reported(self) -> None:
        pool = ScriptedPool([_CRASH])

        assert await _delegate(pool) == "[error] Delegation to 'claude' failed: process_crashed: agent exited"
        assert pool.starts == 2

    async def test_a_crash_after_a_tool_call_is_not_run_again(self) -> None:
        pool = ScriptedPool([calls("edit"), _CRASH], [FINISH])

        receipt = await _delegate(pool)

        assert "(process_crashed)" in receipt
        assert "and 1 tool call:" in receipt
        assert pool.starts == 1

    async def test_a_crash_the_runtime_calls_final_is_not_run_again(self) -> None:
        pool = ScriptedPool([fails(AcpErrorCode.PROCESS_CRASHED, "launch refused", retryable=False)], [FINISH])

        assert "launch refused" in await _delegate(pool)
        assert pool.starts == 1

    @pytest.mark.parametrize(
        "code",
        [AcpErrorCode.RATE_LIMITED, AcpErrorCode.UNKNOWN, AcpErrorCode.TIMEOUT, AcpErrorCode.AUTH_FAILED],
    )
    async def test_a_failure_that_is_not_a_crash_is_not_run_again_even_when_the_runtime_calls_it_retryable(
        self, code: AcpErrorCode
    ) -> None:
        pool = ScriptedPool([fails(code, "nope", retryable=True)], [FINISH])

        assert "[error]" in await _delegate(pool)
        assert pool.starts == 1


class TestTheLogLine:
    async def test_it_carries_the_category_the_facts_and_the_attempts_and_no_stack(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = ScriptedPool([calls(), calls(), fails(AcpErrorCode.RATE_LIMITED, "slow down", retryable=True)])

        with caplog.at_level(logging.DEBUG, logger=_TOOL_LOGGER):
            await _delegate(pool)

        (record,) = _records(caplog, "acp_invoke_error")
        message = record.getMessage()
        assert "agent=claude category=rate_limited retryable=True elapsed=" in message
        assert message.endswith("tools=2 attempts=1 error=slow down")
        assert record.exc_info is None

    async def test_a_rerun_is_logged_and_the_final_line_counts_both_attempts(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = ScriptedPool([_CRASH])

        with caplog.at_level(logging.DEBUG, logger=_TOOL_LOGGER):
            await _delegate(pool)

        assert len(_records(caplog, "acp_invoke_retry")) == 1
        (record,) = _records(caplog, "acp_invoke_error")
        assert record.getMessage().endswith("tools=0 attempts=2 error=agent exited")

    @pytest.mark.parametrize(
        ("code", "level"),
        [
            (AcpErrorCode.RATE_LIMITED, logging.WARNING),
            (AcpErrorCode.TIMEOUT, logging.WARNING),
            (AcpErrorCode.AUTH_FAILED, logging.ERROR),
            (AcpErrorCode.UNKNOWN, logging.ERROR),
            (AcpErrorCode.PROCESS_CRASHED, logging.ERROR),
        ],
    )
    async def test_a_rate_limit_and_a_timeout_are_warnings_and_every_other_failure_is_an_error(
        self, caplog: pytest.LogCaptureFixture, code: AcpErrorCode, level: int
    ) -> None:
        pool = ScriptedPool([fails(code, "nope", retryable=False)])

        with caplog.at_level(logging.DEBUG, logger=_TOOL_LOGGER):
            await _delegate(pool)

        (record,) = _records(caplog, "acp_invoke_error")
        assert record.levelno == level
        assert record.exc_info is None

    async def test_an_exception_nobody_expected_is_logged_with_its_stack(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = make_pool({"claude": config()})

        async def explode(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            raise RuntimeError("boom")
            yield  # unreachable: makes the stand-in an async generator, which fails at its first step

        pool.run_turn = explode
        tool = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)

        with caplog.at_level(logging.DEBUG, logger=_TOOL_LOGGER):
            result = await tool.ainvoke({"agent_name": "claude", "task": "t", "mode": "persistent"})

        assert result == "[error] Delegation to 'claude' failed: RuntimeError: boom"
        (record,) = _records(caplog, "acp_invoke_error")
        assert record.levelno == logging.ERROR
        assert record.exc_info is not None
