"""The stage that puts a tool's approval-card summary into a waiting call's card context.

[INPUT]
- myrm_agent_harness.agent.middlewares._session_context::clear_active_tools_for_tests, set_active_resolved_tools (POS: publish the tools a run uses)
- myrm_agent_harness.agent.middlewares.approval.batch_processor.decide.call_summary (POS: the stage under test, its time limit included)
- myrm_agent_harness.agent.middlewares.approval.batch_processor.decide.state::CallState (POS: one call's card context)
- myrm_agent_harness.utils.call_summary::CallSummary, CallSummaryDeclaration, with_call_summary (POS: the contract a tool declares)

[OUTPUT]
Fails when a well-formed summary does not reach the card context, when a call gets a summary from a tool that declares none or
from a tool of another name, when the summary is not given the call's arguments or does not keep the context other stages
wrote, or when a missing, slow, failing or malformed summary is not dropped with a WARNING.

[POS]
tests/agent/middlewares/approval/batch_processor/test_call_summary_stage.py; the stage only looks the tool up and records its
result, so these cases call it directly with tools published the way a run publishes them.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from typing import cast

import pytest
from langchain_core.messages import ToolCall
from langchain_core.tools import tool

from myrm_agent_harness.agent.middlewares._session_context import (
    clear_active_tools_for_tests,
    set_active_resolved_tools,
)
from myrm_agent_harness.agent.middlewares.approval.batch_processor.decide import call_summary as stage
from myrm_agent_harness.agent.middlewares.approval.batch_processor.decide.state import CallState
from myrm_agent_harness.utils.call_summary import CallSummary, CallSummaryDeclaration, with_call_summary

TOOL = "cron_manage_tool"
TOOL_INPUT: dict[str, object] = {"action": "run", "job_id": "j1"}
RUN = CallSummary(en='Run scheduled task "Daily report" now', zh="立即运行定时任务「Daily report」")
Summarize = Callable[[dict[str, object]], Awaitable[CallSummary | None]]


@pytest.fixture(autouse=True)
def _no_published_tools() -> Iterator[None]:
    clear_active_tools_for_tests()
    yield
    clear_active_tools_for_tests()


def _publish(declaration: CallSummaryDeclaration | None, name: str = TOOL) -> None:
    @tool(name)
    def manage(action: str, job_id: str) -> str:
        """Manage a scheduled task."""
        return f"{action} {job_id}"

    set_active_resolved_tools([manage if declaration is None else with_call_summary(manage, declaration)])


def _declaring(summarize: Summarize) -> CallSummaryDeclaration:
    return CallSummaryDeclaration(summarize=summarize)


def _answering(summary: CallSummary | None) -> Summarize:
    async def summarize(tool_input: dict[str, object]) -> CallSummary | None:
        return summary

    return summarize


def _call() -> CallState:
    return CallState.begin(0, ToolCall(type="tool_call", name=TOOL, args=TOOL_INPUT, id="c1"))


async def test_a_declared_summary_reaches_the_card_context() -> None:
    _publish(_declaring(_answering(RUN)))
    call = _call()

    await stage.attach_call_summary(call)

    assert call.context()["call_summary"] == {"en": RUN.en, "zh": RUN.zh}


async def test_the_summary_is_written_from_the_call_arguments() -> None:
    seen: list[dict[str, object]] = []

    async def summarize(tool_input: dict[str, object]) -> CallSummary | None:
        seen.append(tool_input)
        return RUN

    _publish(_declaring(summarize))

    await stage.attach_call_summary(_call())

    assert seen == [TOOL_INPUT]


async def test_a_summary_joins_the_card_context_other_stages_wrote() -> None:
    _publish(_declaring(_answering(RUN)))
    call = _call()
    call.context()["high_risk"] = True

    await stage.attach_call_summary(call)

    assert call.context() == {"high_risk": True, "call_summary": {"en": RUN.en, "zh": RUN.zh}}


async def test_a_call_gets_no_summary_when_no_tools_are_published() -> None:
    call = _call()

    await stage.attach_call_summary(call)

    assert call.extra_ctx is None


async def test_a_tool_that_declares_no_summary_gives_none() -> None:
    _publish(None)
    call = _call()

    await stage.attach_call_summary(call)

    assert call.extra_ctx is None


async def test_a_call_is_matched_to_the_published_tool_by_name() -> None:
    _publish(_declaring(_answering(RUN)), name="other_tool")
    call = _call()

    await stage.attach_call_summary(call)

    assert call.extra_ctx is None


async def test_a_summary_of_none_leaves_the_card_without_one() -> None:
    _publish(_declaring(_answering(None)))
    call = _call()

    await stage.attach_call_summary(call)

    assert call.extra_ctx is None


async def test_a_slow_summary_is_dropped_after_the_time_limit(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(stage, "CALL_SUMMARY_TIMEOUT_SECONDS", 0.01)

    async def slow(tool_input: dict[str, object]) -> CallSummary | None:
        await asyncio.sleep(10)
        return RUN

    _publish(_declaring(slow))
    call = _call()

    with caplog.at_level(logging.WARNING):
        await stage.attach_call_summary(call)

    assert call.extra_ctx is None
    assert "took longer than" in caplog.text


def test_the_time_limit_is_two_seconds() -> None:
    assert stage.CALL_SUMMARY_TIMEOUT_SECONDS == 2.0


async def test_a_summary_that_raises_is_dropped_with_one_warning(caplog: pytest.LogCaptureFixture) -> None:
    async def broken(tool_input: dict[str, object]) -> CallSummary | None:
        raise RuntimeError("store unavailable")

    _publish(_declaring(broken))
    call = _call()

    with caplog.at_level(logging.WARNING):
        await stage.attach_call_summary(call)

    assert call.extra_ctx is None
    assert caplog.text.count("[CALL_SUMMARY]") == 1


@pytest.mark.parametrize(
    "summary",
    [
        pytest.param(cast(CallSummary, {"en": "Run it", "zh": "运行"}), id="not-a-summary"),
        pytest.param(CallSummary(en="   ", zh="运行"), id="blank-english"),
        pytest.param(CallSummary(en="Run it", zh=""), id="blank-chinese"),
        pytest.param(CallSummary(en=cast(str, 1), zh="运行"), id="english-not-text"),
    ],
)
async def test_a_malformed_summary_is_dropped_with_a_warning(
    summary: CallSummary, caplog: pytest.LogCaptureFixture
) -> None:
    _publish(_declaring(_answering(summary)))
    call = _call()

    with caplog.at_level(logging.WARNING):
        await stage.attach_call_summary(call)

    assert call.extra_ctx is None
    assert "is not a non-empty en/zh pair" in caplog.text
