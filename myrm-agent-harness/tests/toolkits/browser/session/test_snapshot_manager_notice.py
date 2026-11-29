"""A snapshot the token budget cut comes with a notice for the user, and the notice never holds the snapshot up."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.session import snapshot_manager
from myrm_agent_harness.toolkits.browser.session.snapshot_manager import SnapshotManager
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import PageCapture

_CAPTURE = "myrm_agent_harness.toolkits.browser.session.snapshot_manager.capture_page_snapshot"
_DISPATCH = "myrm_agent_harness.utils.event_utils.dispatch_custom_event"


def _capture(*, truncated: bool) -> PageCapture:
    return PageCapture(
        tree='- button "Go" [ref=e1]',
        refs={"e1": RefInfo(role="button", name="Go")},
        blocked={},
        document="document-1",
        truncated=truncated,
    )


async def _settle(manager: SnapshotManager) -> None:
    """Wait for the notices the manager has started (their outcome is read from the logs and the mock)."""
    await asyncio.gather(*manager._notice_tasks, return_exceptions=True)


class TestTruncationNotice:
    async def test_a_cut_snapshot_posts_one_warning_notice(self) -> None:
        manager = SnapshotManager(MagicMock())
        dispatch = AsyncMock()

        with patch(_CAPTURE, AsyncMock(return_value=_capture(truncated=True))), patch(_DISPATCH, dispatch):
            result = await manager.get_snapshot(diff=False)
            await _settle(manager)

        dispatch.assert_awaited_once()
        event_name, notice = dispatch.await_args.args
        assert event_name == "agent_status"
        assert (notice["step_key"], notice["status"], notice["metadata"]) == (
            "ux_warning_truncated",
            "warning",
            {"type": "aria_truncation"},
        )
        assert notice["items"][0]["text"].startswith("Warning: The ARIA snapshot was intelligently truncated")
        assert "e1" in result.refs
        assert manager._notice_tasks == set()

    async def test_a_snapshot_within_the_budget_posts_nothing(self) -> None:
        manager = SnapshotManager(MagicMock())
        dispatch = AsyncMock()

        with patch(_CAPTURE, AsyncMock(return_value=_capture(truncated=False))), patch(_DISPATCH, dispatch):
            await manager.get_snapshot(diff=False)

        dispatch.assert_not_awaited()
        assert manager._notice_tasks == set()

    async def test_a_notice_that_fails_is_logged_and_the_snapshot_is_still_returned(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        manager = SnapshotManager(MagicMock())
        dispatch = AsyncMock(side_effect=RuntimeError("stream closed"))

        with (
            caplog.at_level(logging.WARNING, logger=snapshot_manager.logger.name),
            patch(_CAPTURE, AsyncMock(return_value=_capture(truncated=True))),
            patch(_DISPATCH, dispatch),
        ):
            result = await manager.get_snapshot(diff=False)
            await _settle(manager)

        assert "e1" in result.refs
        assert "Background snapshot event dispatch failed: stream closed" in caplog.text


async def _wait_forever() -> None:
    await asyncio.Event().wait()


class TestBackgroundExceptionConsumer:
    async def test_a_cancelled_notice_is_not_an_error(self, caplog: pytest.LogCaptureFixture) -> None:
        task = asyncio.create_task(_wait_forever())
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        with caplog.at_level(logging.WARNING, logger=snapshot_manager.logger.name):
            snapshot_manager._consume_background_exception(task)

        assert caplog.records == []

    async def test_a_finished_notice_is_not_an_error(self, caplog: pytest.LogCaptureFixture) -> None:
        async def done() -> None:
            return None

        task = asyncio.create_task(done())
        await task

        with caplog.at_level(logging.WARNING, logger=snapshot_manager.logger.name):
            snapshot_manager._consume_background_exception(task)

        assert caplog.records == []
