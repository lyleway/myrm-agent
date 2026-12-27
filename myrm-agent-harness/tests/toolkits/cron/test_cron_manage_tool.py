"""cron_manage tool, add action: expiry parsing, limits, validation, naming, and the model and agent a job inherits."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_params import _parse_expires_after
from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore

# ---------------------------------------------------------------------------
# _parse_expires_after
# ---------------------------------------------------------------------------


class TestParseExpiresAfter:
    def test_empty_returns_none(self) -> None:
        assert _parse_expires_after("") is None
        assert _parse_expires_after("  ") is None

    def test_days(self) -> None:
        result = _parse_expires_after("3d")
        assert result is not None
        assert (result - datetime.now(UTC)).days in (2, 3)

    def test_weeks(self) -> None:
        result = _parse_expires_after("2w")
        assert result is not None
        assert (result - datetime.now(UTC)).days in (13, 14)

    def test_minutes(self) -> None:
        result = _parse_expires_after("30m")
        assert result is not None
        assert timedelta(minutes=29) < result - datetime.now(UTC) <= timedelta(minutes=30)

    def test_a_month_is_thirty_days(self) -> None:
        result = _parse_expires_after("30d")
        assert result is not None
        assert (result - datetime.now(UTC)).days in (29, 30)

    def test_iso_datetime(self) -> None:
        result = _parse_expires_after("2030-01-01T00:00:00")
        assert result is not None
        assert result.year == 2030
        assert result.tzinfo is not None

    def test_iso_datetime_with_tz(self) -> None:
        result = _parse_expires_after("2030-06-15T12:00:00+08:00")
        assert result is not None
        assert result.year == 2030

    def test_invalid_raises(self) -> None:
        with pytest.raises((ValueError, TypeError)):
            _parse_expires_after("invalid-date")


# ---------------------------------------------------------------------------
# _parse_expires_after boundary values
# ---------------------------------------------------------------------------


class TestParseExpiresAfterBoundary:
    def test_one_day(self) -> None:
        result = _parse_expires_after("1d")
        assert result is not None
        delta = result - datetime.now(UTC)
        assert 0 <= delta.days <= 1

    def test_one_week(self) -> None:
        result = _parse_expires_after("1w")
        assert result is not None
        delta = result - datetime.now(UTC)
        assert 6 <= delta.days <= 7

    def test_one_minute(self) -> None:
        result = _parse_expires_after("1m")
        assert result is not None
        assert timedelta(seconds=59) < result - datetime.now(UTC) <= timedelta(minutes=1)

    def test_large_value(self) -> None:
        result = _parse_expires_after("365d")
        assert result is not None
        delta = result - datetime.now(UTC)
        assert 364 <= delta.days <= 365

    def test_duration_past_the_datetime_range_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="beyond the supported date range"):
            _parse_expires_after("3000000d")


# ---------------------------------------------------------------------------
# max_fires / expires_after in add
# ---------------------------------------------------------------------------


class TestAddWithLimits:
    @pytest.mark.asyncio
    async def test_add_with_max_fires(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check stock price",
                "every_minutes": 30,
                "recurring_confirmed": True,
                "max_fires": 100,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["max_fires"] == 100

        job = await manager.get_job(parsed["job_id"])
        assert job is not None
        assert job.max_fires == 100

    @pytest.mark.asyncio
    async def test_add_with_expires_after_duration(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "monitor air quality",
                "every_minutes": 60,
                "recurring_confirmed": True,
                "expires_after": "7d",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert "expires_at" in parsed

        job = await manager.get_job(parsed["job_id"])
        assert job is not None
        assert job.expires_at is not None
        assert (job.expires_at - datetime.now(UTC)).days in (6, 7)

    @pytest.mark.asyncio
    async def test_add_with_expires_after_iso(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "temp task",
                "at": (datetime.now(UTC) + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S"),
                "expires_after": (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%S"),
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

    @pytest.mark.asyncio
    async def test_add_with_invalid_expires_after(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "test",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "expires_after": "not-a-date",
            }
        )
        assert "Invalid expires_after: 'not-a-date'" in result

    @pytest.mark.asyncio
    async def test_add_zero_max_fires_means_unlimited(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "unlimited task",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "max_fires": 0,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert "max_fires" not in parsed

        job = await manager.get_job(parsed["job_id"])
        assert job is not None
        assert job.max_fires is None


# ---------------------------------------------------------------------------
# Add: prompt/command validation
# ---------------------------------------------------------------------------


class TestAddValidation:
    @pytest.mark.asyncio
    async def test_add_both_prompt_and_command(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "agent task",
                "command": "ls -la",
                "every_minutes": 10,
                "recurring_confirmed": True,
            }
        )
        assert "not both" in result

    @pytest.mark.asyncio
    async def test_add_neither_prompt_nor_command(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "every_minutes": 10,
                "recurring_confirmed": True,
            }
        )
        assert "required" in result

    @pytest.mark.asyncio
    async def test_add_shell_command(self, tool) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "command": "echo hello",
                "every_minutes": 10,
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["job_type"] == "Shell"


# ---------------------------------------------------------------------------
# Auto-generated name
# ---------------------------------------------------------------------------


class TestAutoName:
    @pytest.mark.asyncio
    async def test_add_agent_auto_name(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check the weather forecast in Tokyo",
                "every_minutes": 60,
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["name"]
        assert len(parsed["name"]) > 0

    @pytest.mark.asyncio
    async def test_add_shell_auto_name(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "command": "df -h",
                "every_minutes": 30,
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["name"]

    @pytest.mark.asyncio
    async def test_add_with_custom_name(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "name": "my-custom-task",
            }
        )
        parsed = json.loads(result)
        assert parsed["name"] == "my-custom-task"

    @pytest.mark.asyncio
    async def test_add_shell_with_custom_name(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "command": "ls",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "name": "shell-custom",
            }
        )
        parsed = json.loads(result)
        assert parsed["name"] == "shell-custom"


# ---------------------------------------------------------------------------
# Model fallback (current_model)
# ---------------------------------------------------------------------------


class TestModelFallback:
    @pytest.mark.asyncio
    async def test_add_uses_current_model_when_model_empty(self, manager: CronManager) -> None:
        tools = create_cron_tools(manager, current_model="openai/gpt-4o")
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
        assert parsed["status"] == "success"
        assert parsed["model"] == "openai/gpt-4o"

    @pytest.mark.asyncio
    async def test_add_explicit_model_overrides_current(self, manager: CronManager) -> None:
        tools = create_cron_tools(manager, current_model="openai/gpt-4o")
        t = tools[0]
        result = await t.ainvoke(
            {
                "action": "add",
                "prompt": "check",
                "every_minutes": 10,
                "recurring_confirmed": True,
                "model": "anthropic/claude-sonnet-4-20250514",
            }
        )
        parsed = json.loads(result)
        assert parsed["model"] == "anthropic/claude-sonnet-4-20250514"


class TestAgentIdInheritance:
    """Verify agent_id is passed through create_cron_tools to created jobs."""

    @pytest.mark.asyncio
    async def test_add_inherits_agent_id(self, manager: CronManager, store: InMemoryCronStore) -> None:
        tools = create_cron_tools(manager, current_model="m", agent_id="my-agent")
        tool = tools[0]
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "analyse logs",
                "at": "2099-01-01T00:00:00",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        job = await store.get_job(parsed["job_id"])
        assert job is not None
        assert job.agent_id == "my-agent"

    @pytest.mark.asyncio
    async def test_add_without_agent_id(self, manager: CronManager, store: InMemoryCronStore) -> None:
        tools = create_cron_tools(manager, current_model="m")
        tool = tools[0]
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "simple task",
                "at": "2099-06-01T00:00:00",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        job = await store.get_job(parsed["job_id"])
        assert job is not None
        assert job.agent_id is None
