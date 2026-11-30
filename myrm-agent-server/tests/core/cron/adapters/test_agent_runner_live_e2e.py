"""Live cron adapter run with a real model (Lane-C).

Exercises the full AgentJobRunner path: profile resolve -> tool intersect ->
GeneralAgentParams -> AgentFactory -> real LLM -> JobResult.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.cron.types import (
    CronJob,
    DeliveryConfig,
    JobStatus,
    JobType,
    Schedule,
    ScheduleKind,
)

from app.core.cron.adapters.agent_runner import AgentJobRunner
from tests.api.agent.conftest import _build_mock_user_configs

pytestmark = pytest.mark.e2e


def _make_ping_job() -> CronJob:
    return CronJob(
        id="cron-live-ping",
        name="LivePing",
        job_type=JobType.AGENT,
        schedule=Schedule(kind=ScheduleKind.CRON, expr="0 2 * * *"),
        status=JobStatus.ACTIVE,
        prompt="Reply with exactly the word PONG and nothing else.",
        delivery=DeliveryConfig(channel="chat"),
        timeout_seconds=120,
        max_retries=0,
    )


async def test_live_cron_run_returns_model_output() -> None:
    # The sandboxed database holds no provider, so the runner is served the provider of the test model from ``.env.test``.
    configs = AsyncMock(return_value=_build_mock_user_configs())
    with patch("app.core.channel_bridge.config_loader.load_user_configs", configs):
        result = await AgentJobRunner().run(_make_ping_job())
    assert result.success, f"cron run failed: {result.error}"
    assert result.output is not None and "PONG" in result.output
