"""cron_manage tool, add action: schedule builder, active hours, chat binding and the shape of the reply."""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.manager import CronManager

# ---------------------------------------------------------------------------
# Schedule builder edge cases
# ---------------------------------------------------------------------------


class TestScheduleBuilder:
    @pytest.mark.asyncio
    async def test_add_no_schedule_param(self, tool) -> None:
        result = await tool.ainvoke({"action": "add", "prompt": "test"})
        assert "Provide a schedule" in result

    @pytest.mark.asyncio
    async def test_add_multiple_schedule_params(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "test",
                "cron_expr": "0 9 * * *",
                "every_minutes": 30,
                "recurring_confirmed": True,
            }
        )
        assert "only ONE" in result

    @pytest.mark.asyncio
    async def test_add_interval_too_small(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "test",
                "every_minutes": 2,
                "recurring_confirmed": True,
            }
        )
        assert "every_minutes must be >= 5" in result

    @pytest.mark.asyncio
    async def test_add_with_cron_expr(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "daily check",
                "cron_expr": "0 9 * * *",
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

    @pytest.mark.asyncio
    async def test_add_with_at_one_shot(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "remind me",
                "at": "2030-12-31T23:59:00",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

    @pytest.mark.asyncio
    async def test_add_recurring_without_confirmation(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "test",
                "every_minutes": 10,
            }
        )
        assert "recurring_confirmed=true" in result


# ---------------------------------------------------------------------------
# Active hours
# ---------------------------------------------------------------------------


class TestActiveHours:
    @pytest.mark.asyncio
    async def test_add_with_active_hours(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "business hours only",
                "every_minutes": 30,
                "recurring_confirmed": True,
                "active_start": "09:00",
                "active_end": "18:00",
                "active_tz": "Asia/Shanghai",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"


# ---------------------------------------------------------------------------
# Active hours partial input
# ---------------------------------------------------------------------------


class TestActiveHoursPartial:
    @pytest.mark.asyncio
    async def test_active_start_only_ignored(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "test",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "active_start": "09:00",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

    @pytest.mark.asyncio
    async def test_active_end_only_ignored(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "test",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "active_end": "18:00",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"


# ---------------------------------------------------------------------------
# chat_id passing
# ---------------------------------------------------------------------------


class TestChatIdPassing:
    @pytest.mark.asyncio
    async def test_add_with_chat_id(self, manager: CronManager) -> None:
        tools = create_cron_tools(manager, current_model="test", chat_id="chat-123")
        t = tools[0]
        result = await t.ainvoke(
            {
                "action": "add",
                "prompt": "check",
                "every_minutes": 10,
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        job = await manager.get_job(parsed["job_id"])
        assert job is not None
        assert job.chat_id == "chat-123"


# ---------------------------------------------------------------------------
# Add response format validation
# ---------------------------------------------------------------------------


class TestAddResponseFormat:
    @pytest.mark.asyncio
    async def test_add_response_contains_all_fields(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check weather",
                "cron_expr": "0 9 * * *",
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        assert "status" in parsed
        assert "action" in parsed
        assert "job_id" in parsed
        assert "name" in parsed
        assert "job_type" in parsed
        assert "schedule" in parsed
        assert "next_run" in parsed
        assert parsed["action"] == "add"
        assert parsed["job_type"] == "Agent"

    @pytest.mark.asyncio
    async def test_add_response_with_tz(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check",
                "cron_expr": "0 9 * * *",
                "recurring_confirmed": True,
                "tz": "Asia/Shanghai",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
