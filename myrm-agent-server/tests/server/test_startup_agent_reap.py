"""The boot sweep of the external coding agents a killed server left running.

[INPUT]
- app.server.lifespan.startup_tasks::_reap_orphaned_agents (POS: the boot task under test)
- myrm_agent_harness.api.delegation::reap_orphaned_agents (POS: the sweep it runs)

[OUTPUT]
- Coverage that the boot task runs the sweep off the event loop, reports what it ended, and that a sweep which fails is
  reported without stopping the start

[POS]
A server killed with SIGKILL runs no cleanup, so an agent it started, and the commands that agent started, run on. The
sweep is what ends them when the next server starts. It runs among the warm-up tasks, which are gathered, so an
exception escaping this one would be reported as the start failing.
"""

from __future__ import annotations

import threading
from unittest.mock import Mock

import pytest

from app.server.lifespan import startup_tasks


async def test_the_boot_task_runs_the_sweep_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    ran_on: list[int] = []

    def sweep() -> int:
        ran_on.append(threading.get_ident())
        return 0

    monkeypatch.setattr("myrm_agent_harness.api.delegation.reap_orphaned_agents", sweep)

    await startup_tasks._reap_orphaned_agents()

    assert ran_on
    assert ran_on != [threading.get_ident()]


async def test_what_the_sweep_ended_is_reported(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr("myrm_agent_harness.api.delegation.reap_orphaned_agents", Mock(return_value=3))

    with caplog.at_level("WARNING"):
        await startup_tasks._reap_orphaned_agents()

    assert "Ended 3 process(es) left running by a server that no longer exists" in caplog.text


async def test_a_sweep_that_ended_nothing_says_nothing(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr("myrm_agent_harness.api.delegation.reap_orphaned_agents", Mock(return_value=0))

    with caplog.at_level("INFO"):
        await startup_tasks._reap_orphaned_agents()

    assert "left running by a server" not in caplog.text


async def test_a_failing_sweep_is_reported_and_does_not_stop_the_start(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "myrm_agent_harness.api.delegation.reap_orphaned_agents", Mock(side_effect=OSError("too many open files"))
    )

    with caplog.at_level("WARNING"):
        await startup_tasks._reap_orphaned_agents()

    assert "Orphaned agent sweep skipped: too many open files" in caplog.text
