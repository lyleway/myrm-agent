"""cron_manage tool: execution policy, delivery targets and the guard that blocks mutation inside a cron run."""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_tools import (
    enter_cron_execution_context,
    exit_cron_execution_context,
)
from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.types import (
    JobType,
    Schedule,
    ScheduleKind,
)

# ---------------------------------------------------------------------------
# Execution policy (required_capabilities / tools_allowed)
# ---------------------------------------------------------------------------


class TestExecutionPolicy:
    @pytest.mark.asyncio
    async def test_add_persists_tools_allowed_and_capabilities(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "Summarize inbox",
                "cron_expr": "0 9 * * *",
                "recurring_confirmed": True,
                "required_capabilities": "web_search_tool, net_fetch",
                "tools_allowed": "web_search, memory",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        job = await manager.get_job(str(parsed["job_id"]))
        assert job is not None
        assert job.required_capabilities == ("web_search_tool", "net_fetch")
        assert job.tools_allowed == ("web_search", "memory")

    @pytest.mark.asyncio
    async def test_update_persists_tools_allowed_and_capabilities(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="policy-job",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.CRON, expr="0 10 * * *"),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "tools_allowed": "web_search",
                "required_capabilities": "web_search_tool",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        updated = await manager.get_job(job.id)
        assert updated is not None
        assert updated.tools_allowed == ("web_search",)
        assert updated.required_capabilities == ("web_search_tool",)

    @pytest.mark.asyncio
    async def test_add_tools_allowed_csv_strips_whitespace(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "Research digest",
                "cron_expr": "0 6 * * *",
                "recurring_confirmed": True,
                "tools_allowed": " web_search , wiki ",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        job = await manager.get_job(str(parsed["job_id"]))
        assert job is not None
        assert job.tools_allowed == ("web_search", "wiki")


# ---------------------------------------------------------------------------
# Delivery resolution
# ---------------------------------------------------------------------------


class TestDeliveryResolution:
    @pytest.mark.asyncio
    async def test_add_with_feishu_webhook(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "monitor",
                "every_minutes": 60,
                "recurring_confirmed": True,
                "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/xxx",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

    @pytest.mark.asyncio
    async def test_add_with_generic_webhook(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "monitor",
                "every_minutes": 60,
                "recurring_confirmed": True,
                "webhook_url": "https://hooks.slack.com/services/xxx",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"


# ---------------------------------------------------------------------------
# Failure webhook
# ---------------------------------------------------------------------------


class TestFailureWebhook:
    @pytest.mark.asyncio
    async def test_add_with_failure_webhook(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "monitor",
                "every_minutes": 30,
                "recurring_confirmed": True,
                "failure_webhook_url": "https://hooks.slack.com/alert",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        job = await manager.get_job(parsed["job_id"])
        assert job is not None
        assert job.failure_delivery is not None
        assert job.failure_delivery.channel == "webhook"


# ---------------------------------------------------------------------------
# Lark Suite delivery
# ---------------------------------------------------------------------------


class TestLarkSuiteDelivery:
    @pytest.mark.asyncio
    async def test_add_with_larksuite_webhook(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "monitor",
                "every_minutes": 60,
                "recurring_confirmed": True,
                "webhook_url": "https://open.larksuite.com/open-apis/bot/v2/hook/xxx",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"


# ---------------------------------------------------------------------------
# Cron execution guard (ContextVar)
# ---------------------------------------------------------------------------


class TestCronExecutionGuard:
    @pytest.mark.asyncio
    async def test_add_blocked_during_cron_execution(self, tool) -> None:
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke(
                {
                    "action": "add",
                    "prompt": "should be blocked",
                    "every_minutes": 10,
                    "recurring_confirmed": True,
                }
            )
            assert "cannot create or modify" in result
            assert "infinite task chains" in result
        finally:
            exit_cron_execution_context(token)

    @pytest.mark.asyncio
    async def test_update_blocked_during_cron_execution(self, tool) -> None:
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke(
                {
                    "action": "update",
                    "job_id": "any-id",
                    "prompt": "blocked",
                }
            )
            assert "cannot create or modify" in result
        finally:
            exit_cron_execution_context(token)

    @pytest.mark.asyncio
    async def test_list_allowed_during_cron_execution(self, tool) -> None:
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke({"action": "list"})
            assert "no" in result.lower() or "task" in result.lower()
        finally:
            exit_cron_execution_context(token)


# ---------------------------------------------------------------------------
# ContextVar guard — mutating actions blocked in cron execution context
# ---------------------------------------------------------------------------


class TestCronGuardMutatingBlocked:
    @pytest.mark.asyncio
    async def test_pause_blocked_during_cron_execution(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke({"action": "pause", "job_id": job.id})
            assert "cannot create or modify" in result
        finally:
            exit_cron_execution_context(token)

    @pytest.mark.asyncio
    async def test_resume_blocked_during_cron_execution(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        await manager.pause_job(job.id)
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke({"action": "resume", "job_id": job.id})
            assert "cannot create or modify" in result
        finally:
            exit_cron_execution_context(token)

    @pytest.mark.asyncio
    async def test_remove_blocked_during_cron_execution(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke({"action": "remove", "job_id": job.id})
            assert "cannot create or modify" in result
        finally:
            exit_cron_execution_context(token)

    @pytest.mark.asyncio
    async def test_run_blocked_during_cron_execution(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        token = enter_cron_execution_context()
        try:
            result = await tool.ainvoke({"action": "run", "job_id": job.id})
            assert "cannot create or modify" in result
        finally:
            exit_cron_execution_context(token)
