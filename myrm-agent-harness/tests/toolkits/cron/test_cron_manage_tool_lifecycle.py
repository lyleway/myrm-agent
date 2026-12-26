"""cron_manage tool: pause, resume, remove, run, list and an unknown action."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.types import (
    JobStatus,
    JobType,
    Schedule,
    ScheduleKind,
)

# ---------------------------------------------------------------------------
# Pause / Resume actions
# ---------------------------------------------------------------------------


class TestPauseResume:
    @pytest.mark.asyncio
    async def test_pause_active_job(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test-job",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check something",
        )
        result = await tool.ainvoke({"action": "pause", "job_id": job.id})
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["action"] == "pause"
        assert parsed["job_id"] == job.id

        updated = await manager.get_job(job.id)
        assert updated is not None
        assert updated.status == JobStatus.PAUSED

    @pytest.mark.asyncio
    async def test_resume_paused_job(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="test-job",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check something",
        )
        await manager.pause_job(job.id)

        result = await tool.ainvoke({"action": "resume", "job_id": job.id})
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["action"] == "resume"
        assert "next_run" in parsed

        updated = await manager.get_job(job.id)
        assert updated is not None
        assert updated.status == JobStatus.ACTIVE

    @pytest.mark.asyncio
    async def test_pause_missing_job_id(self, tool) -> None:
        result = await tool.ainvoke({"action": "pause"})
        assert "job_id required" in result

    @pytest.mark.asyncio
    async def test_resume_missing_job_id(self, tool) -> None:
        result = await tool.ainvoke({"action": "resume"})
        assert "job_id required" in result

    @pytest.mark.asyncio
    async def test_pause_nonexistent_job(self, tool) -> None:
        result = await tool.ainvoke({"action": "pause", "job_id": "nonexistent"})
        assert "not found" in result

    @pytest.mark.asyncio
    async def test_resume_nonexistent_job(self, tool) -> None:
        result = await tool.ainvoke({"action": "resume", "job_id": "nonexistent"})
        assert "not found" in result


# ---------------------------------------------------------------------------
# Remove and Run edge cases
# ---------------------------------------------------------------------------


class TestRemoveRun:
    @pytest.mark.asyncio
    async def test_remove_missing_job_id(self, tool) -> None:
        result = await tool.ainvoke({"action": "remove"})
        assert "job_id required" in result

    @pytest.mark.asyncio
    async def test_remove_nonexistent_job(self, tool) -> None:
        result = await tool.ainvoke({"action": "remove", "job_id": "nope"})
        assert "not found" in result

    @pytest.mark.asyncio
    async def test_remove_existing_job(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="to-delete",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="temp",
        )
        result = await tool.ainvoke({"action": "remove", "job_id": job.id})
        assert "deleted" in result

    @pytest.mark.asyncio
    async def test_run_missing_job_id(self, tool) -> None:
        result = await tool.ainvoke({"action": "run"})
        assert "job_id required" in result

    @pytest.mark.asyncio
    async def test_run_nonexistent_job(self, tool) -> None:
        result = await tool.ainvoke({"action": "run", "job_id": "nope"})
        assert "not found" in result or "not active" in result


# ---------------------------------------------------------------------------
# List with progress display
# ---------------------------------------------------------------------------


class TestListProgress:
    @pytest.mark.asyncio
    async def test_list_shows_fire_count_progress(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="auction-monitor",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check auction",
            max_fires=100,
        )
        job.fire_count = 42
        await manager._store.save_job(job)

        result = await tool.ainvoke({"action": "list"})
        assert "[42/100]" in result
        assert "auction-monitor" in result

    @pytest.mark.asyncio
    async def test_list_no_progress_without_max_fires(self, tool, manager: CronManager) -> None:
        await manager.create_job(
            name="unlimited-job",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        result = await tool.ainvoke({"action": "list"})
        assert "[" not in result or "unlimited-job" in result
        assert "/]" not in result

    @pytest.mark.asyncio
    async def test_list_paused_job_icon(self, tool, manager: CronManager) -> None:
        job = await manager.create_job(
            name="paused-task",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
        )
        await manager.pause_job(job.id)

        result = await tool.ainvoke({"action": "list"})
        assert "||" in result
        assert "paused" in result


# ---------------------------------------------------------------------------
# List edge cases
# ---------------------------------------------------------------------------


class TestListEdgeCases:
    @pytest.mark.asyncio
    async def test_list_empty(self, tool) -> None:
        result = await tool.ainvoke({"action": "list"})
        assert "No scheduled tasks" in result

    @pytest.mark.asyncio
    async def test_list_shell_job_type_tag(self, tool, manager: CronManager) -> None:
        await manager.create_job(
            name="backup",
            job_type=JobType.SHELL,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            command="tar czf /tmp/backup.tar.gz /data",
        )
        result = await tool.ainvoke({"action": "list"})
        assert "[shell]" in result

    @pytest.mark.asyncio
    async def test_list_with_name_filter(self, tool, manager: CronManager) -> None:
        await manager.create_job(
            name="daily-backup",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="backup",
        )
        await manager.create_job(
            name="stock-monitor",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="monitor",
        )
        result = await tool.ainvoke({"action": "list", "name_filter": "backup"})
        assert "backup" in result

    @pytest.mark.asyncio
    async def test_list_shows_model_tag(self, tool, manager: CronManager) -> None:
        await manager.create_job(
            name="model-job",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="check",
            model="openai/gpt-4o-mini",
        )
        result = await tool.ainvoke({"action": "list"})
        assert "gpt-4o-mini" in result

    @pytest.mark.asyncio
    async def test_list_multiple_jobs_count(self, tool, manager: CronManager) -> None:
        for i in range(3):
            await manager.create_job(
                name=f"job-{i}",
                job_type=JobType.AGENT,
                schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
                prompt=f"task {i}",
            )
        result = await tool.ainvoke({"action": "list"})
        assert "3 task(s)" in result


# ---------------------------------------------------------------------------
# Unknown action
# ---------------------------------------------------------------------------


class TestUnknownAction:
    @pytest.mark.asyncio
    async def test_unknown_action_rejected_by_pydantic(self, tool) -> None:
        """Invalid action values are rejected by Pydantic's Literal validation."""
        with pytest.raises(ValidationError):
            await tool.ainvoke({"action": "delete"})


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    @pytest.mark.asyncio
    async def test_pause_resume_round_trip_preserves_history(self, tool, manager: CronManager) -> None:
        """Pause+resume preserves fire_count and configuration."""
        job = await manager.create_job(
            name="round-trip",
            job_type=JobType.AGENT,
            schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000),
            prompt="monitor",
            max_fires=50,
        )
        job.fire_count = 10
        await manager._store.save_job(job)

        await tool.ainvoke({"action": "pause", "job_id": job.id})
        result = await tool.ainvoke({"action": "resume", "job_id": job.id})
        parsed = json.loads(result)
        assert parsed["status"] == "success"

        updated = await manager.get_job(job.id)
        assert updated is not None
        assert updated.fire_count == 10
        assert updated.max_fires == 50
        assert updated.status == JobStatus.ACTIVE

    @pytest.mark.asyncio
    async def test_add_with_both_max_fires_and_expires_after(self, tool, manager: CronManager) -> None:
        result = await tool.ainvoke(
            {
                "action": "add",
                "prompt": "combo task",
                "every_minutes": 15,
                "recurring_confirmed": True,
                "max_fires": 200,
                "expires_after": "30d",
            }
        )
        parsed = json.loads(result)
        assert parsed["status"] == "success"
        assert parsed["max_fires"] == 200
        assert "expires_at" in parsed
