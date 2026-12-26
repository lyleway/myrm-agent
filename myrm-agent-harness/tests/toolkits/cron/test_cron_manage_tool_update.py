"""cron_manage tool, update action: limits, edge cases and which fields change."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.types import (
    JobType,
    Schedule,
    ScheduleKind,
)

# ---------------------------------------------------------------------------
# max_fires / expires_after in update
# ---------------------------------------------------------------------------


class TestUpdateWithLimits:
    @pytest.mark.asyncio
    async def test_update_max_fires(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "max_fires": 50,
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["max_fires"] == 50

    @pytest.mark.asyncio
    async def test_update_expires_after(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "expires_after": "2w",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert "expires_at" in parsed


# ---------------------------------------------------------------------------
# Update edge cases
# ---------------------------------------------------------------------------


class TestUpdateEdgeCases:
    @pytest.mark.asyncio
    async def test_update_missing_job_id(self, tool) -> None:
        result = await tool.ainvoke({"action": "update"})
        assert "job_id required" in result

    @pytest.mark.asyncio
    async def test_update_nonexistent_job(self, tool) -> None:
        result = await tool.ainvoke({"action": "update", "job_id": "nope"})
        assert "not found" in result

    @pytest.mark.asyncio
    async def test_update_of_a_job_removed_meanwhile_is_reported_as_not_found(
        self, tool, manager: CronManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        # The job is deleted between the lookup that finds it and the write that edits it.
        monkeypatch.setattr(manager, "update_job", AsyncMock(return_value=None))
        result = await tool.ainvoke({"action": "update", "job_id": job.id, "prompt": "new prompt"})
        assert result == f"Task {job.id} not found."

    @pytest.mark.asyncio
    async def test_update_invalid_session_mode(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke({"action": "update", "job_id": job.id, "session_mode": "weekly"})
        assert "Invalid session_mode 'weekly'" in result
        stored = await manager.get_job(job.id)
        assert stored is not None
        assert stored.session_target == job.session_target

    @pytest.mark.asyncio
    async def test_update_invalid_expires_after(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "expires_after": "not-a-date",
            }
        )
        assert "Invalid expires_after: 'not-a-date'" in result

    @pytest.mark.asyncio
    async def test_update_with_schedule_change(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "cron_expr": "0 10 * * *",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

    @pytest.mark.asyncio
    async def test_update_schedule_build_error(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "cron_expr": "0 9 * * *",
                "every_minutes": 10,
            }
        )
        assert "only ONE" in result

    @pytest.mark.asyncio
    async def test_update_with_max_fires_shows_fire_count(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "max_fires": 50,
            }
        )
        parsed = json.loads(result)
        assert parsed["max_fires"] == 50
        assert "fire_count" in parsed

    @pytest.mark.asyncio
    async def test_update_with_expires_at_in_response(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "expires_after": "3d",
            }
        )
        parsed = json.loads(result)
        assert "expires_at" in parsed


# ---------------------------------------------------------------------------
# Update: prompt/name/command changes
# ---------------------------------------------------------------------------


class TestUpdateFieldChanges:
    @pytest.mark.asyncio
    async def test_update_prompt(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="old prompt",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "prompt": "new prompt",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"

        updated = await manager.get_job(job.id)
        assert updated is not None
        assert updated.prompt == "new prompt"

    @pytest.mark.asyncio
    async def test_update_name(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="old-name",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "name": "new-name",
            }
        )
        parsed = json.loads(result)
        assert parsed["name"] == "new-name"

    @pytest.mark.asyncio
    async def test_update_model(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
            model="old-model",
        )
        result = await tool.ainvoke(
            {
                "action": "update",
                "job_id": job.id,
                "model": "new-model",
            }
        )
        parsed = json.loads(result)
        assert parsed["model"] == "new-model"
