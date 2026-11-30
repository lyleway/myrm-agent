"""Fixtures of the cron_manage tool tests: a manager over the in-memory store and the tool it backs."""

from __future__ import annotations

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.engine.scheduler import CronScheduler
from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore
from myrm_agent_harness.toolkits.cron.types import CronConfig, CronJob, JobResult


class FakeDelivery:
    async def deliver(self, job: CronJob, result: JobResult) -> None:
        return None


@pytest.fixture
def store() -> InMemoryCronStore:
    return InMemoryCronStore()


@pytest.fixture
def scheduler(store: InMemoryCronStore) -> CronScheduler:
    return CronScheduler(
        store=store,
        runners={},
        delivery=FakeDelivery(),
        config=CronConfig(),
    )


@pytest.fixture
def manager(store: InMemoryCronStore, scheduler: CronScheduler) -> CronManager:
    return CronManager(store, scheduler, shell_enabled=True)


@pytest.fixture
def tool(manager: CronManager) -> BaseTool:
    return create_cron_tools(manager, current_model="test-model")[0]
