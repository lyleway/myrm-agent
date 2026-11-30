"""cron_manage tool: context_from chaining, monitor configuration and the platform-level fields."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_params import (
    _build_monitor_config,
    _parse_context_from,
)
from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore
from myrm_agent_harness.toolkits.cron.types import (
    JobType,
    Schedule,
    ScheduleKind,
)

# ---------------------------------------------------------------------------
# _parse_context_from tests
# ---------------------------------------------------------------------------


class TestParseContextFrom:
    """Tests for the _parse_context_from helper."""

    def test_empty_string(self) -> None:
        assert _parse_context_from("") == ()

    def test_whitespace_only(self) -> None:
        assert _parse_context_from("   ") == ()

    def test_single_id(self) -> None:
        assert _parse_context_from("abc123") == ("abc123",)

    def test_multiple_ids(self) -> None:
        assert _parse_context_from("abc,def,ghi") == ("abc", "def", "ghi")

    def test_whitespace_stripped(self) -> None:
        assert _parse_context_from(" abc , def , ghi ") == ("abc", "def", "ghi")

    def test_duplicates_removed(self) -> None:
        assert _parse_context_from("abc,def,abc,ghi,def") == ("abc", "def", "ghi")

    def test_empty_segments_filtered(self) -> None:
        assert _parse_context_from("abc,,def,,,ghi") == ("abc", "def", "ghi")


# ---------------------------------------------------------------------------
# context_from in cron_manage tool
# ---------------------------------------------------------------------------


class TestCronManageContextFrom:
    """Tests for context_from parameter in cron_manage add/update/list."""

    @pytest.mark.asyncio
    async def test_add_with_context_from(self, manager: CronManager, store: InMemoryCronStore) -> None:
        ref_job = await manager.create_job(
            name="Data Collector",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.ONCE, run_at=datetime(2099, 1, 1, tzinfo=UTC)),
            prompt="collect data",
        )
        tools = create_cron_tools(manager, current_model="m")
        tool = tools[0]
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "analyze data",
                "at": "2099-06-01T00:00:00",
                "context_from": ref_job.id,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed.get("context_from") == [ref_job.id]

        created = await store.get_job(parsed["job_id"])
        assert created is not None
        assert created.context_from == (ref_job.id,)

    @pytest.mark.asyncio
    async def test_add_with_invalid_context_from(self, manager: CronManager) -> None:
        tools = create_cron_tools(manager, current_model="m")
        tool = tools[0]
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "analyze",
                "at": "2099-06-01T00:00:00",
                "context_from": "nonexistent-job",
            }
        )
        assert "non-existent" in result

    @pytest.mark.asyncio
    async def test_list_shows_context_from(self, manager: CronManager, store: InMemoryCronStore) -> None:
        ref_job = await manager.create_job(
            name="Source",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.ONCE, run_at=datetime(2099, 1, 1, tzinfo=UTC)),
            prompt="collect",
        )
        await manager.create_job(
            name="Consumer",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.ONCE, run_at=datetime(2099, 1, 1, tzinfo=UTC)),
            prompt="analyze",
            context_from=(ref_job.id,),
        )
        tools = create_cron_tools(manager, current_model="m")
        tool = tools[0]
        result = await tool.ainvoke({"action": "list"})
        assert ref_job.id in result


# ---------------------------------------------------------------------------
# _build_monitor_config
# ---------------------------------------------------------------------------


class TestBuildMonitorConfig:
    """Validates all branches of _build_monitor_config."""

    def test_enable_set(self):
        err, cfg, clear = _build_monitor_config("set", True)
        assert err is None
        assert cfg is not None
        assert cfg.monitor_type == "set"
        assert cfg.enabled is True
        assert clear is False

    def test_enable_hash(self):
        err, cfg, clear = _build_monitor_config("hash", True)
        assert err is None
        assert cfg is not None
        assert cfg.monitor_type == "hash"
        assert clear is False

    def test_enable_timeseries_rejected(self):
        err, cfg, clear = _build_monitor_config("timeseries", True)
        assert err is not None
        assert "Invalid monitor_type" in err
        assert cfg is None
        assert clear is False

    def test_enable_default_type(self):
        err, cfg, clear = _build_monitor_config("", True)
        assert err is None
        assert cfg is not None
        assert cfg.monitor_type == "set"
        assert clear is False

    def test_off_disables(self):
        err, cfg, clear = _build_monitor_config("off", False)
        assert err is None
        assert cfg is None
        assert clear is True

    def test_off_ignores_enabled_flag(self):
        err, cfg, clear = _build_monitor_config("off", True)
        assert err is None
        assert cfg is None
        assert clear is True

    def test_off_case_insensitive(self):
        err, _cfg, clear = _build_monitor_config("  OFF  ", False)
        assert err is None
        assert clear is True

    def test_default_no_op(self):
        err, cfg, clear = _build_monitor_config("", False)
        assert err is None
        assert cfg is None
        assert clear is False

    def test_invalid_type(self):
        err, cfg, clear = _build_monitor_config("invalid", True)
        assert err is not None
        assert "Invalid" in err
        assert cfg is None
        assert clear is False

    def test_contradictory_input(self):
        err, cfg, clear = _build_monitor_config("set", False)
        assert err is not None
        assert "monitor_enabled" in err
        assert cfg is None
        assert clear is False


# ---------------------------------------------------------------------------
# Monitor via cron_manage tool (E2E through agent tool)
# ---------------------------------------------------------------------------


class TestMonitorViaCronManageTool:
    """E2E tests: create with monitor, then disable via monitor_type='off'."""

    @pytest.mark.asyncio
    async def test_add_with_monitor_then_disable(self, tool, manager: CronManager):
        """Full lifecycle: add with monitor → verify → disable with 'off' → verify."""
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check price",
                "every_minutes": 60,
                "recurring_confirmed": True,
                "monitor_type": "set",
                "monitor_enabled": True,
            }
        )
        parsed = json.loads(result)
        job_id = parsed["job_id"]
        assert parsed.get("monitor") == "set"

        job = await manager.get_job(job_id)
        assert job is not None
        assert job.monitor_config is not None
        assert job.monitor_config.monitor_type == "set"
        assert job.monitor_config.enabled is True

        result2 = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job_id,
                "monitor_type": "off",
            }
        )
        parsed2 = json.loads(result2)
        assert parsed2["status"] == "success"

        job_after = await manager.get_job(job_id)
        assert job_after is not None
        assert job_after.monitor_config is None

    @pytest.mark.asyncio
    async def test_add_without_monitor_then_enable(self, tool, manager: CronManager):
        """Add without monitor → enable via update → verify."""
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "daily report",
                "every_minutes": 1440,
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        job_id = parsed["job_id"]
        assert "monitor" not in parsed

        result2 = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job_id,
                "monitor_type": "hash",
                "monitor_enabled": True,
            }
        )
        parsed2 = json.loads(result2)
        assert parsed2.get("monitor") == "hash"

        job = await manager.get_job(job_id)
        assert job is not None
        assert job.monitor_config is not None
        assert job.monitor_config.monitor_type == "hash"

    @pytest.mark.asyncio
    async def test_update_with_invalid_monitor_type(self, tool, manager: CronManager):
        """Invalid monitor_type returns error, job unchanged."""
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "check status",
                "every_minutes": 30,
                "recurring_confirmed": True,
            }
        )
        parsed = json.loads(result)
        job_id = parsed["job_id"]

        result2 = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job_id,
                "monitor_type": "bogus",
                "monitor_enabled": True,
            }
        )
        assert "Invalid" in result2

    @pytest.mark.asyncio
    async def test_list_shows_monitor_tag(self, tool, manager: CronManager):
        """List output includes [Δset] tag for monitored jobs."""
        await tool.ainvoke(
            {
                "action": "add",
                "prompt": "monitor something",
                "every_minutes": 60,
                "recurring_confirmed": True,
                "monitor_type": "set",
                "monitor_enabled": True,
            }
        )
        result = await tool.ainvoke({"action": "list"})
        assert "Δset" in result


class TestCronPlatformV2:
    @pytest.mark.asyncio
    async def test_blueprints_action_on_demand(self, manager: CronManager) -> None:
        tools = create_cron_tools(
            manager,
            blueprint_catalog_provider=lambda: "catalog-line-1",
        )
        result = await tools[0].ainvoke({"action": "blueprints"})
        assert result == "catalog-line-1"

    @pytest.mark.asyncio
    async def test_tool_description_has_no_injected_catalog(self, manager: CronManager) -> None:
        tools = create_cron_tools(
            manager,
            blueprint_catalog_provider=lambda: "INJECTED_SHOULD_NOT_APPEAR",
        )
        description = tools[0].description or ""
        assert "INJECTED_SHOULD_NOT_APPEAR" not in description

    @pytest.mark.asyncio
    async def test_reminder_job_create(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "Take a break",
                "at": "2030-01-01T10:00:00",
                "reminder": True,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["job_type"] == "Reminder"
        jobs = await manager.list_jobs()
        assert jobs[0].job_type == JobType.REMINDER

    @pytest.mark.asyncio
    async def test_default_delivery_when_webhook_empty(self, manager: CronManager) -> None:
        from myrm_agent_harness.toolkits.cron.types import DeliveryConfig

        tools = create_cron_tools(
            manager,
            default_delivery=DeliveryConfig(channel="telegram", target="chat-99"),
        )
        result = await tools[0].ainvoke(
            {
                "action": "add",
                "prompt": "ping",
                "at": "2030-01-01T10:00:00",
            }
        )
        assert json.loads(result)["status"] == "success"
        jobs = await manager.list_jobs()
        assert jobs[0].delivery.channel == "telegram"
        assert jobs[0].delivery.target == "chat-99"
