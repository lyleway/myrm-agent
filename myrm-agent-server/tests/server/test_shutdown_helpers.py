"""Each stop helper stops its own component, and a helper that promises to swallow a failure logs it instead of raising.

[INPUT]
- app.server.shutdown (POS: the stop functions the lifespan awaits when the server shuts down)

[OUTPUT]
- Coverage that the helpers stop the cron scheduler, the channel gateway, the task worker, the checkpointers, the
  maintenance daemon and the Harness background tasks with the arguments the shutdown relies on, and that the helpers
  which catch their component's failure (the subagent checkpointer close, the background-task wait, the observability
  shutdown) log it and return

[POS]
Server tests. The lifespan awaits these helpers one after another or side by side; a helper that raised where the lifespan
does not expect it would cut the steps after it short, so the ones that promise to swallow a failure are held to it.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.server import shutdown as shutdown_helpers

_SUBAGENT_CHECKPOINTER = "myrm_agent_harness.api.close_subagent_checkpointer"
_BACKGROUND_WAIT = "myrm_agent_harness.agent.skill_agent.wait_all_background_tasks"


@pytest.mark.asyncio
async def test_the_cron_scheduler_is_stopped() -> None:
    scheduler = SimpleNamespace(stop=AsyncMock())

    with patch("app.core.cron.adapters.setup.get_cron_scheduler", return_value=scheduler):
        await shutdown_helpers.safe_stop_cron()

    scheduler.stop.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_the_channel_gateway_is_stopped() -> None:
    with patch("app.core.channel_bridge.setup.stop_channel_gateway", new=AsyncMock()) as stop:
        await shutdown_helpers.safe_stop_gateway()

    stop.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_the_task_worker_is_stopped() -> None:
    with patch("app.lifecycle.task_worker.stop_task_worker", new=AsyncMock()) as stop:
        await shutdown_helpers.safe_stop_task_worker()

    stop.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_the_maintenance_daemon_gets_five_seconds_to_stop() -> None:
    daemon = SimpleNamespace(stop=AsyncMock())

    with patch("app.services.background.daemon.maintenance_daemon", new=daemon):
        await shutdown_helpers.safe_stop_maintenance_daemon()

    daemon.stop.assert_awaited_once_with(timeout_seconds=5.0)


@pytest.mark.asyncio
async def test_the_checkpointer_is_cleaned_up_before_the_subagent_checkpointer_closes() -> None:
    order: list[str] = []

    async def cleanup() -> None:
        order.append("checkpointer")

    async def close_subagent() -> None:
        order.append("subagent checkpointer")

    with patch(_SUBAGENT_CHECKPOINTER, new=close_subagent):
        await shutdown_helpers.safe_close_checkpointer(cleanup)

    assert order == ["checkpointer", "subagent checkpointer"]


@pytest.mark.asyncio
async def test_without_a_checkpointer_only_the_subagent_checkpointer_closes() -> None:
    with patch(_SUBAGENT_CHECKPOINTER, new=AsyncMock()) as close_subagent:
        await shutdown_helpers.safe_close_checkpointer(None)

    close_subagent.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_a_subagent_checkpointer_that_fails_to_close_is_logged_and_does_not_stop_the_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch(_SUBAGENT_CHECKPOINTER, new=AsyncMock(side_effect=RuntimeError("database closed"))),
        caplog.at_level(logging.DEBUG, logger=shutdown_helpers.logger.name),
    ):
        await shutdown_helpers.safe_close_checkpointer(None)

    assert "Subagent checkpointer close error: database closed" in caplog.text


@pytest.mark.asyncio
async def test_the_background_tasks_get_thirty_seconds_to_finish() -> None:
    with patch(_BACKGROUND_WAIT, new=AsyncMock()) as wait:
        await shutdown_helpers.safe_wait_background_tasks()

    wait.assert_awaited_once_with(timeout_seconds=30.0)


@pytest.mark.asyncio
async def test_a_background_wait_that_fails_is_logged_and_does_not_stop_the_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch(_BACKGROUND_WAIT, new=AsyncMock(side_effect=RuntimeError("loop closed"))),
        caplog.at_level(logging.WARNING, logger=shutdown_helpers.logger.name),
    ):
        await shutdown_helpers.safe_wait_background_tasks()

    assert "Harness background tasks wait failed: loop closed" in caplog.text


@pytest.mark.asyncio
async def test_an_observability_shutdown_that_fails_is_logged_and_does_not_stop_the_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch("myrm_agent_harness.infra.tracing.shutdown_observability", side_effect=RuntimeError("exporter hung")),
        caplog.at_level(logging.WARNING, logger=shutdown_helpers.logger.name),
    ):
        await shutdown_helpers.safe_shutdown_observability()

    assert "Observability shutdown failed: exporter hung" in caplog.text
