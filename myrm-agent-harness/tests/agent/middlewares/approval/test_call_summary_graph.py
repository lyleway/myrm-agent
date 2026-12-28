"""A change to a scheduled task waits for a person with the task's name on its card, through the shipped middleware stack.

The cron tool's update, remove and run each pause a real run for an approval card. The card's action request carries the
task's name in ``callSummary``; the review config never does. The six cases the approval stage must hold on the shipped stack,
and the time limit that bounds it as a seventh:
1. a run that publishes its tools carries the name;
2. the session-key fallback alone carries it too;
3. a tool that was not published waits without a name;
4. a summary that raises waits without a name, with one WARNING;
5. a name with an invisible character reaches the card escaped;
6. a card the security reviewer suggests refusing carries the name too;
7. a summary that runs past the time limit waits without a name, with one WARNING.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver

import myrm_agent_harness.agent.security.approval_flow as approval_flow
from myrm_agent_harness.agent._internals._agent_build import create_registry
from myrm_agent_harness.agent.middlewares._session_context import (
    clear_active_tools_for_tests,
    set_active_resolved_tools,
    set_approval_session,
    set_approval_user_id,
    set_security_config,
    set_workspace_root,
)
from myrm_agent_harness.agent.middlewares.approval import get_approval_rate_limiter
from myrm_agent_harness.agent.middlewares.approval.batch_processor import register_security_reviewer
from myrm_agent_harness.agent.middlewares.approval.batch_processor.decide import call_summary as stage
from myrm_agent_harness.agent.middlewares.approval.helpers import clear_all_session_denials_for_tests
from myrm_agent_harness.agent.security.types import PrivacyPolicy, ReviewDecision, SecurityConfig
from myrm_agent_harness.agent.tool_management import ToolSource
from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.types import CronJob, Schedule, ScheduleKind
from myrm_agent_harness.utils.call_summary import CallSummary, CallSummaryDeclaration, with_call_summary
from tests.agent.middlewares.approval.cron_run_support import FixedReviewer
from tests.support.cron_manager_stack import ManagerStack, make_manager_stack
from tests.support.shipped_graph import shipped_agent

EVERY_HOUR = Schedule(kind=ScheduleKind.INTERVAL, interval_ms=3_600_000)
DAILY = "Daily report"
THREAD: RunnableConfig = {"configurable": {"thread_id": "t"}}
RUN_EN = 'Run scheduled task "Daily report" now'
RUN_ZH = "立即运行定时任务「Daily report」"

CHANGES = pytest.mark.parametrize(
    ("action", "en", "zh"),
    [
        ("update", 'Update scheduled task "Daily report"', "修改定时任务「Daily report」"),
        ("run", RUN_EN, RUN_ZH),
        (
            "remove",
            'Delete scheduled task "Daily report", with its run records and monitor baseline',
            "删除定时任务「Daily report」，连带删除其运行记录与监视基线",
        ),
    ],
    ids=["update", "run", "remove"],
)


@pytest.fixture(autouse=True)
def _interactive_run(tmp_path: Path) -> Iterator[None]:
    """A person is at the run: its calls wait for a card, and nothing bypasses the approval stack."""
    approval_flow._allowlist = approval_flow.Allowlist()
    clear_all_session_denials_for_tests()
    get_approval_rate_limiter().reset(None)
    clear_active_tools_for_tests()
    register_security_reviewer(None)
    set_security_config(SecurityConfig(yolo_mode_enabled=False, privacy_policy=PrivacyPolicy(enabled=False)))
    set_workspace_root(str(tmp_path))
    set_approval_session("web-session")
    set_approval_user_id("user-1")
    yield
    register_security_reviewer(None)
    clear_active_tools_for_tests()
    set_security_config(None)
    set_workspace_root("")
    set_approval_session("")
    set_approval_user_id("")


def _publish(stack: ManagerStack) -> BaseTool:
    """The cron tool as a run publishes it: the tools its registry resolves to, which the approval stage looks up."""
    cron = create_cron_tools(stack.manager)[0]
    registry = create_registry()
    registry.register_many([cron], source=ToolSource.USER)
    set_active_resolved_tools(registry.resolve())
    return cron


async def _pause(cron: BaseTool, tool_input: dict[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    """Run one call of *cron* until it waits for a person; returns the card's action request and review config."""
    _, agent = shipped_agent(
        [AIMessage(content="", tool_calls=[{"id": "c1", "name": cron.name, "args": tool_input}])],
        [cron],
        checkpointer=InMemorySaver(),
    )
    paused = await agent.ainvoke({"messages": [HumanMessage(content="go")]}, THREAD)
    assert "__interrupt__" in paused
    payload = paused["__interrupt__"][0].value
    action, review = payload["actionRequests"][0], payload["reviewConfigs"][0]
    assert isinstance(action, dict)
    assert isinstance(review, dict)
    return action, review


@CHANGES
async def test_a_published_change_waits_with_the_task_named_on_its_card(action: str, en: str, zh: str) -> None:
    stack = make_manager_stack()
    job = await stack.create(DAILY, EVERY_HOUR)
    cron = _publish(stack)

    card, review = await _pause(cron, {"action": action, "job_id": job.id})

    assert card["callSummary"] == {"en": en, "zh": zh}
    assert "callSummary" not in review


async def test_the_session_key_fallback_carries_the_name_when_the_run_context_holds_no_tools() -> None:
    stack = make_manager_stack()
    job = await stack.create(DAILY, EVERY_HOUR)
    cron = create_cron_tools(stack.manager)[0]
    # Published from a copy of the context: the session map holds the tools, the test's own context does not.
    contextvars.copy_context().run(set_active_resolved_tools, [cron])

    card, _ = await _pause(cron, {"action": "run", "job_id": job.id})

    assert card["callSummary"] == {"en": RUN_EN, "zh": RUN_ZH}


async def test_a_tool_that_was_not_published_waits_without_a_name() -> None:
    stack = make_manager_stack()
    job = await stack.create(DAILY, EVERY_HOUR)
    cron = create_cron_tools(stack.manager)[0]

    card, _ = await _pause(cron, {"action": "run", "job_id": job.id})

    assert "callSummary" not in card


async def test_a_summary_that_raises_waits_without_a_name_and_logs_one_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stack = make_manager_stack()
    job = await stack.create(DAILY, EVERY_HOUR)
    cron = _publish(stack)

    async def unavailable(job_id: str) -> CronJob | None:
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(stack.manager, "get_job", unavailable)

    with caplog.at_level(logging.WARNING):
        card, _ = await _pause(cron, {"action": "run", "job_id": job.id})

    assert "callSummary" not in card
    assert caplog.text.count("[CALL_SUMMARY]") == 1


async def test_a_name_with_an_invisible_character_reaches_the_card_escaped() -> None:
    stack = make_manager_stack()
    job = await stack.create("Daily\u202ereport", EVERY_HOUR)
    cron = _publish(stack)

    card, _ = await _pause(cron, {"action": "run", "job_id": job.id})

    assert card["callSummary"] == {
        "en": 'Run scheduled task "Daily\\u{202E}report" now',
        "zh": "立即运行定时任务「Daily\\u{202E}report」",
    }


async def test_a_card_the_reviewer_suggests_refusing_carries_the_name_too() -> None:
    register_security_reviewer(FixedReviewer(ReviewDecision.DENY))
    stack = make_manager_stack()
    job = await stack.create(DAILY, EVERY_HOUR)
    cron = _publish(stack)

    card, review = await _pause(cron, {"action": "remove", "job_id": job.id})

    assert review["smartDenied"] is True
    summary = card["callSummary"]
    assert isinstance(summary, dict)
    assert str(summary["en"]).startswith("Delete scheduled task")


async def test_a_summary_that_runs_past_the_time_limit_waits_without_a_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(stage, "CALL_SUMMARY_TIMEOUT_SECONDS", 0.01)
    stack = make_manager_stack()
    job = await stack.create(DAILY, EVERY_HOUR)

    async def slow(tool_input: dict[str, object]) -> CallSummary | None:
        await asyncio.sleep(10)
        return None

    cron = with_call_summary(create_cron_tools(stack.manager)[0], CallSummaryDeclaration(summarize=slow))
    registry = create_registry()
    registry.register_many([cron], source=ToolSource.USER)
    set_active_resolved_tools(registry.resolve())

    with caplog.at_level(logging.WARNING):
        card, _ = await _pause(cron, {"action": "run", "job_id": job.id})

    assert "callSummary" not in card
    assert "took longer than" in caplog.text
