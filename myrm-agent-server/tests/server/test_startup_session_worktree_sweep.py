"""The boot sweep of the git worktrees chats left behind.

[INPUT]
- app.server.lifespan.startup_tasks::_sweep_session_worktrees (POS: the boot task under test)
- app.services.workspace.session_worktree.remove::sweep_orphans (POS: the sweep it runs)

[OUTPUT]
- Coverage that the boot task runs the sweep and that a sweep which fails is reported without stopping the start

[POS]
A deletion that a restart cut short leaves worktrees whose chat is gone; the sweep is what frees them. It runs among the
warm-up tasks, which are gathered, so an exception escaping this one would be reported as the start failing.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.server.lifespan import startup_tasks


async def test_the_boot_task_runs_the_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    sweep = AsyncMock()
    monkeypatch.setattr("app.services.workspace.session_worktree.remove.sweep_orphans", sweep)

    await startup_tasks._sweep_session_worktrees()

    sweep.assert_awaited_once_with()


async def test_a_failing_sweep_is_reported_and_does_not_stop_the_start(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "app.services.workspace.session_worktree.remove.sweep_orphans", AsyncMock(side_effect=OSError("database is locked"))
    )

    with caplog.at_level("WARNING"):
        await startup_tasks._sweep_session_worktrees()

    assert "Session worktree sweep skipped: database is locked" in caplog.text
