"""The orphan sweep entrypoints forward the retention window, report what they removed and survive a failing sweep.

Both entrypoints wrap a sweep from ``runtime.context.cleanup`` for the periodic cleanup: a pass that removed files is
reported to the context metrics, and a pass that raises is logged and counted as zero, so one bad pass never stops the
next one.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.runtime.context import cleanup_ops
from myrm_agent_harness.runtime.context.cleanup import CONTEXT_RETENTION_DAYS
from myrm_agent_harness.runtime.paths.execution_paths import PERSISTENT_ROOT_ENV

_DAY_S = 86400


@pytest.fixture
def context_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / ".context"
    root.mkdir()
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(tmp_path))
    return root


@pytest.fixture
def reported(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stands in for the metrics hook, so a test sees whether and what a pass reported."""
    hook = MagicMock()
    monkeypatch.setattr(cleanup_ops, "record_cleanup", hook)
    return hook


def _create_aged_file(path: Path, age_days: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("content")
    stamp = time.time() - age_days * _DAY_S
    os.utime(path, (stamp, stamp))


def test_the_local_pass_removes_what_aged_out_and_reports_the_count(context_root: Path, reported: MagicMock) -> None:
    stale = context_root / "chat_abc" / "compacted" / "old.txt"
    recent = context_root / "chat_abc" / "compacted" / "recent.txt"
    _create_aged_file(stale, CONTEXT_RETENTION_DAYS + 1)
    _create_aged_file(recent, CONTEXT_RETENTION_DAYS - 1)

    assert cleanup_ops.cleanup_orphan_context_files() == 1

    assert not stale.exists()
    assert recent.exists()
    reported.assert_called_once_with("orphan", 1)


def test_the_local_pass_reports_nothing_when_nothing_aged_out(context_root: Path, reported: MagicMock) -> None:
    recent = context_root / "chat_abc" / "compacted" / "recent.txt"
    _create_aged_file(recent, CONTEXT_RETENTION_DAYS - 1)

    assert cleanup_ops.cleanup_orphan_context_files() == 0

    assert recent.exists()
    reported.assert_not_called()


def test_the_local_pass_forwards_its_retention_window(monkeypatch: pytest.MonkeyPatch) -> None:
    sweep = MagicMock(return_value=0)
    monkeypatch.setattr(cleanup_ops, "cleanup_context_files_local", sweep)

    cleanup_ops.cleanup_orphan_context_files(retention_days=3)

    sweep.assert_called_once_with(3)


def test_a_failing_local_pass_is_logged_and_counted_as_zero(
    monkeypatch: pytest.MonkeyPatch, reported: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(cleanup_ops, "cleanup_context_files_local", MagicMock(side_effect=OSError("disk gone")))

    with caplog.at_level(logging.WARNING, logger=cleanup_ops.logger.name):
        assert cleanup_ops.cleanup_orphan_context_files() == 0

    assert "Orphan cleanup failed: disk gone" in caplog.text
    reported.assert_not_called()


async def test_the_async_pass_forwards_its_arguments_and_reports_the_count(
    monkeypatch: pytest.MonkeyPatch, reported: MagicMock
) -> None:
    sweep = AsyncMock(return_value=3)
    monkeypatch.setattr(cleanup_ops, "cleanup_context_files_async", sweep)
    tracker = AsyncMock()

    assert await cleanup_ops.cleanup_orphan_context_files_async(retention_days=7, access_tracker=tracker) == 3

    sweep.assert_awaited_once_with(retention_days=7, access_tracker=tracker)
    reported.assert_called_once_with("orphan", 3)


async def test_the_async_pass_reports_nothing_when_it_removed_nothing(
    monkeypatch: pytest.MonkeyPatch, reported: MagicMock
) -> None:
    monkeypatch.setattr(cleanup_ops, "cleanup_context_files_async", AsyncMock(return_value=0))

    assert await cleanup_ops.cleanup_orphan_context_files_async() == 0

    reported.assert_not_called()


async def test_a_failing_async_pass_is_logged_and_counted_as_zero(
    monkeypatch: pytest.MonkeyPatch, reported: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(cleanup_ops, "cleanup_context_files_async", AsyncMock(side_effect=OSError("disk gone")))

    with caplog.at_level(logging.WARNING, logger=cleanup_ops.logger.name):
        assert await cleanup_ops.cleanup_orphan_context_files_async() == 0

    assert "Orphan cleanup failed: disk gone" in caplog.text
    reported.assert_not_called()
