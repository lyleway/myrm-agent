"""Integration: uninstalling a plugin pauses the cron jobs that name it and leaves the jobs of other work alone.

Nothing sits between the teardown and the data: the plugin's servers are real ``mcpServers`` rows read through the real
``config_service``, and the jobs and their run records live in the production ``SqlAlchemyCronStore``. Only the plugin
bundle directory is redirected to a temporary directory.

The plugin binds two servers, ``ai`` and ``time``. A job of other work that merely contains those letters ("Daily
weather digest", "Email triage", "the main topics", "Bedtime reminder") keeps its row, its status and its run history.
A job that names the plugin or a server as a word, in its name or its prompt, is paused: its row and run history stay,
and its name comes back in the uninstall result.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.cron import (
    CronConfig,
    CronManager,
    CronRunRecord,
    CronScheduler,
    JobType,
    RunStatus,
    Schedule,
    ScheduleKind,
)
from myrm_agent_harness.toolkits.cron.types import JobStatus
from sqlalchemy import delete

from app.core.channel_bridge.config_cache import invalidate_user_configs_cache
from app.core.cron.adapters.entitlement_guarded_manager import EntitlementGuardedCronManager
from app.core.cron.adapters.sqlalchemy_store import SqlAlchemyCronStore
from app.database.connection import get_session_factory
from app.database.models import UserConfig
from app.services.config.service import config_service
from app.services.plugins._uninstall import uninstall_plugin

_PLUGIN = "demo-plugin"
_SERVERS = ("ai", "time")
_EVERY_FIVE_MINUTES = Schedule(kind=ScheduleKind.INTERVAL, interval_ms=300_000, stagger_ms=0)

# name -> prompt. The unrelated jobs contain "ai" or "time" only inside other words.
_UNRELATED = {
    "Daily weather digest": "send the weather",
    "Email triage": "triage the inbox",
    "Standup notes": "summarise the main topics",
    "Bedtime reminder": "remind me to go to bed",
}
_NAMING_THE_PLUGIN = {
    "ai nightly sync": "refresh the index",
    "Demo-Plugin refresh": "refresh the bundle",
}
_NAMING_A_SERVER_IN_THE_PROMPT = {"Weekly report": "ask the AI tool for the numbers"}
_PAUSED = {*_NAMING_THE_PLUGIN, *_NAMING_A_SERVER_IN_THE_PROMPT}


class _NoDelivery:
    async def deliver(self, job: object, result: object) -> None:
        return None


@dataclass(frozen=True, slots=True)
class _Teardown:
    """The jobs seeded before ``uninstall_plugin`` ran, by name, and the manager and store to read them back."""

    result: dict[str, object]
    job_ids: dict[str, str]
    manager: CronManager
    store: SqlAlchemyCronStore


async def _remove_mcp_servers_row() -> None:
    async with get_session_factory()() as session:
        await session.execute(delete(UserConfig).where(UserConfig.config_key == "mcpServers"))
        await session.commit()
    invalidate_user_configs_cache()


@pytest_asyncio.fixture(autouse=True)
async def _clean_mcp_servers_config() -> AsyncIterator[None]:
    await _remove_mcp_servers_row()
    yield
    await _remove_mcp_servers_row()


@pytest_asyncio.fixture
async def teardown(tmp_path: Path) -> AsyncIterator[_Teardown]:
    """Install the plugin, seed every job with one run record, uninstall, and remove what the test left behind."""
    servers = [
        {
            "name": name,
            "type": "stdio",
            "command": f"{name}-server-binary-does-not-exist",
            "enabled": False,
            "extra_params": {"plugin_name": _PLUGIN},
        }
        for name in _SERVERS
    ]
    await config_service.set("mcpServers", {"mcpConfigs": servers}, device_id="plugin-import")
    invalidate_user_configs_cache()

    store = SqlAlchemyCronStore()
    inner = CronManager(store, CronScheduler(store=store, runners={}, delivery=_NoDelivery(), config=CronConfig()))
    job_ids: dict[str, str] = {}
    for name, prompt in {**_UNRELATED, **_NAMING_THE_PLUGIN, **_NAMING_A_SERVER_IN_THE_PROMPT}.items():
        job = await inner.create_job(name, JobType.AGENT, _EVERY_FIVE_MINUTES, prompt=prompt)
        job_ids[name] = job.id
        started = datetime.now(UTC)
        await store.save_run(
            CronRunRecord(
                id=f"run-{job.id}",
                job_id=job.id,
                started_at=started,
                finished_at=started + timedelta(seconds=5),
                duration_ms=5_000,
                status=RunStatus.OK,
            )
        )
    try:
        with (
            patch("app.core.cron.adapters.setup.get_cron_manager", return_value=EntitlementGuardedCronManager(inner)),
            patch("app.core.skills.store.evolution_store.get_evolution_skill_store_db_path", return_value=tmp_path / "skills.db"),
        ):
            result = await uninstall_plugin(_PLUGIN)
        yield _Teardown(result, job_ids, inner, store)
    finally:
        for job_id in job_ids.values():
            await store.delete_job_cascade(job_id)


@pytest.mark.asyncio
async def test_jobs_of_other_work_keep_their_status_and_run_history(teardown: _Teardown) -> None:
    for name in _UNRELATED:
        job = await teardown.manager.get_job(teardown.job_ids[name])
        assert job is not None, name
        assert job.status == JobStatus.ACTIVE, name
        assert await teardown.store.count_runs(job.id) == 1, name


@pytest.mark.asyncio
async def test_jobs_naming_the_plugin_or_a_server_are_paused_and_keep_their_run_history(teardown: _Teardown) -> None:
    paused_names = teardown.result["paused_cron_jobs"]
    assert isinstance(paused_names, list)
    assert set(paused_names) == _PAUSED
    assert len(paused_names) == len(_PAUSED)
    for name in _PAUSED:
        job = await teardown.manager.get_job(teardown.job_ids[name])
        assert job is not None, name
        assert job.status == JobStatus.PAUSED, name
        assert await teardown.store.count_runs(job.id) == 1, name
