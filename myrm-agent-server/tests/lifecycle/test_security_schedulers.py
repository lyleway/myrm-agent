"""The security housekeeping schedulers: each job does one cleanup and survives a failing service, and each boot
registers its job, starts the scheduler (APScheduler 4 runs nothing before that) and stops without leaving state behind."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from apscheduler.triggers.interval import IntervalTrigger

from app.lifecycle.schedulers import security
from app.middleware.auth_audit import AUDIT_LOG_FILE
from tests.support.recording_scheduler import RecordingScheduler


@dataclass(frozen=True)
class _Boot:
    start: Callable[[], Awaitable[None]]
    stop: Callable[[], Awaitable[None]]
    task_attr: str
    scheduler_attr: str | None
    job_id: str
    job: Callable[[], Awaitable[None]]
    every_minutes: int | None  # ``None``: once a day at 04:00


_BOOTS = (
    _Boot(
        security.start_approval_ttl_scheduler,
        security.stop_approval_ttl_scheduler,
        "_approval_ttl_scheduler_task",
        None,
        "approval_ttl_cleanup",
        security._approval_ttl_job,
        5,
    ),
    _Boot(
        security.start_cancellation_cleanup_scheduler,
        security.stop_cancellation_cleanup_scheduler,
        "_cancellation_cleanup_scheduler_task",
        None,
        "cancellation_token_cleanup",
        security._cancellation_token_cleanup_job,
        10,
    ),
    _Boot(
        security.start_login_session_cleanup_scheduler,
        security.stop_login_session_cleanup_scheduler,
        "_login_session_cleanup_scheduler_task",
        "_login_session_cleanup_scheduler",
        "login_session_cleanup",
        security._login_session_cleanup_job,
        5,
    ),
    _Boot(
        security.start_auth_log_cleanup_scheduler,
        security.stop_auth_log_cleanup_scheduler,
        "_auth_log_cleanup_scheduler_task",
        "_auth_log_cleanup_scheduler",
        "auth_log_cleanup",
        security._auth_log_cleanup_job,
        None,
    ),
)


@dataclass(frozen=True)
class _Cleanup:
    run: Callable[[], Awaitable[None]]
    service_call: str  # the call the job delegates to, as a dotted path
    is_async: bool
    kwargs: dict[str, object]
    done_log: str  # logged only when something was removed
    failure_log: str


_CLEANUPS = {
    "approval-ttl": _Cleanup(
        security._approval_ttl_job,
        "app.services.approvals.registry.ApprovalRegistry.cleanup_expired_approvals",
        True,
        {},
        "expired approvals settled",
        "Approval TTL cleanup failed",
    ),
    "cancellation-token": _Cleanup(
        security._cancellation_token_cleanup_job,
        "myrm_agent_harness.utils.runtime.cancellation.CancellationRegistry.cleanup_expired",
        False,
        {"ttl_seconds": 3600},
        "expired tokens removed",
        "CancellationToken cleanup failed",
    ),
    "login-session": _Cleanup(
        security._login_session_cleanup_job,
        "app.channels.storage.login_session_registry.session_store.cleanup_expired",
        True,
        {"ttl_seconds": 300.0},
        "expired sessions removed",
        "Login session cleanup failed",
    ),
}


@pytest.fixture(autouse=True)
def _idle_schedulers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with nothing running, and the approval boot never reaches the real approval store."""
    for boot in _BOOTS:
        monkeypatch.setattr(security, boot.task_attr, None)
        if boot.scheduler_attr:
            monkeypatch.setattr(security, boot.scheduler_attr, None)
    monkeypatch.setattr(security, "_withdraw_orphaned_permission_requests", AsyncMock())


@pytest.fixture
def scheduler(monkeypatch: pytest.MonkeyPatch) -> RecordingScheduler:
    recording = RecordingScheduler()
    monkeypatch.setattr("apscheduler.AsyncScheduler", lambda: recording)
    return recording


def _mock_service(
    cleanup: _Cleanup, monkeypatch: pytest.MonkeyPatch, *, return_value: object = None, side_effect: Exception | None = None
) -> AsyncMock | MagicMock:
    service = AsyncMock() if cleanup.is_async else MagicMock()
    service.return_value = return_value
    service.side_effect = side_effect
    monkeypatch.setattr(cleanup.service_call, service)
    return service


@pytest.mark.parametrize("cleanup", list(_CLEANUPS.values()), ids=list(_CLEANUPS))
@pytest.mark.parametrize("removed", [0, 3])
async def test_a_job_asks_its_service_and_reports_only_what_it_removed(
    cleanup: _Cleanup, removed: int, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    service = _mock_service(cleanup, monkeypatch, return_value=removed)

    with caplog.at_level(logging.INFO, logger=security.logger.name):
        await cleanup.run()

    (service.assert_awaited_once_with if cleanup.is_async else service.assert_called_once_with)(**cleanup.kwargs)
    assert (cleanup.done_log in caplog.text) is (removed > 0)


@pytest.mark.parametrize("cleanup", list(_CLEANUPS.values()), ids=list(_CLEANUPS))
async def test_a_failing_service_is_logged_and_never_reaches_the_scheduler(
    cleanup: _Cleanup, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _mock_service(cleanup, monkeypatch, side_effect=RuntimeError("db is locked"))

    with caplog.at_level(logging.WARNING, logger=security.logger.name):
        await cleanup.run()

    assert f"{cleanup.failure_log}: db is locked" in caplog.text


async def test_the_auth_log_job_prunes_archives_older_than_the_retention(monkeypatch: pytest.MonkeyPatch) -> None:
    rotator = MagicMock()
    rotator.config.archive_dir = "archive"
    monkeypatch.setattr("app.middleware.auth_audit._get_rotator", lambda: rotator)
    monkeypatch.setattr("app.config.settings.get_settings", lambda: SimpleNamespace(auth_audit_log_retention_days=45))

    await security._auth_log_cleanup_job()

    rotator.cleanup_old_logs.assert_called_once_with(AUDIT_LOG_FILE.parent / "archive", 45)


async def test_a_failing_auth_log_cleanup_is_logged_and_never_reaches_the_scheduler(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def unreadable() -> None:
        raise OSError("log directory is read-only")

    monkeypatch.setattr("app.middleware.auth_audit._get_rotator", unreadable)

    with caplog.at_level(logging.WARNING, logger=security.logger.name):
        await security._auth_log_cleanup_job()

    assert "Auth log cleanup failed: log directory is read-only" in caplog.text


@pytest.mark.parametrize("boot", _BOOTS, ids=[boot.job_id for boot in _BOOTS])
async def test_a_boot_registers_its_job_starts_the_scheduler_and_a_stop_releases_both(
    boot: _Boot, scheduler: RecordingScheduler
) -> None:
    await boot.start()
    task = getattr(security, boot.task_attr)
    try:
        await asyncio.wait_for(scheduler.started.wait(), timeout=10)

        func, trigger = scheduler.registered[boot.job_id]
        assert scheduler.registered.keys() == {boot.job_id}
        assert func is boot.job
        if boot.every_minutes is None:
            # The cron boot: the double types its triggers as intervals, but ``next()`` is common to both kinds.
            first_run = trigger.next()
            assert first_run is not None
            assert (first_run.hour, first_run.minute) == (4, 0)
        else:
            assert isinstance(trigger, IntervalTrigger)
            assert trigger.minutes == boot.every_minutes
        if boot.scheduler_attr:
            assert getattr(security, boot.scheduler_attr) is scheduler
    finally:
        await boot.stop()

    assert task.done()
    assert getattr(security, boot.task_attr) is None
    if boot.scheduler_attr:
        assert getattr(security, boot.scheduler_attr) is None


@pytest.mark.parametrize("boot", _BOOTS, ids=[boot.job_id for boot in _BOOTS])
async def test_a_stop_without_a_running_scheduler_does_nothing(boot: _Boot) -> None:
    await boot.stop()

    assert getattr(security, boot.task_attr) is None


@pytest.mark.parametrize("boot", _BOOTS, ids=[boot.job_id for boot in _BOOTS])
async def test_a_boot_that_cannot_spawn_its_task_is_logged_and_leaves_nothing_running(
    boot: _Boot, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(coroutine: Coroutine[object, object, None], *, name: str) -> asyncio.Task[None]:
        coroutine.close()
        raise RuntimeError("no event loop")

    monkeypatch.setattr(security, "spawn_observed_task", refuse)

    with caplog.at_level(logging.ERROR, logger=security.logger.name):
        await boot.start()

    assert getattr(security, boot.task_attr) is None
    assert "no event loop" in caplog.text


@pytest.mark.parametrize("boot", _BOOTS, ids=[boot.job_id for boot in _BOOTS])
async def test_a_stop_that_cannot_cancel_its_task_is_logged_and_still_clears_the_state(
    boot: _Boot, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stuck = MagicMock(spec=asyncio.Task)
    stuck.cancel.side_effect = RuntimeError("task is stuck")
    monkeypatch.setattr(security, boot.task_attr, stuck)

    with caplog.at_level(logging.ERROR, logger=security.logger.name):
        await boot.stop()

    assert getattr(security, boot.task_attr) is None
    assert "stop failed: task is stuck" in caplog.text
