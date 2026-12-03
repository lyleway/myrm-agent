"""The registries that tests would otherwise leave in a state the next test reads."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
import uvicorn
from myrm_agent_harness.agent.skill_agent import wait_all_background_tasks
from myrm_agent_harness.api import track_background_task
from myrm_agent_harness.api.hooks import configure_background_job_store, get_background_job_store
from myrm_agent_harness.toolkits.code_execution.workspace.storage_root_bind import (
    bind_workspace_storage_root,
    workspace_storage_fs_root_strict,
)

from app.config import deploy_mode
from app.config.deploy_mode import DeployMode, get_deploy_mode
from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.chat.compact import run as compact_run
from app.services.chat.compact.run import CompactRun, get_compact_run
from tests.support.process_state_isolation import deploy_mode_forgotten, forget_tasks_of_closed_loops


def _task_left_pending_on_a_closed_loop() -> asyncio.Task[None]:
    """What a streamed agent turn leaves behind when the loop of its TestClient closes before its cleanup finished.

    Runs on a worker thread: a loop cannot be driven from inside a running one.
    """
    loop = asyncio.new_event_loop()
    task = loop.create_task(asyncio.sleep(3600))
    loop.run_until_complete(asyncio.sleep(0))
    loop.close()
    # No loop will ever resume it, so its destruction is not an event; typeshed does not declare the private flag.
    task._log_destroy_pending = False  # type: ignore[attr-defined]
    return task


@pytest.mark.asyncio
async def test_a_drain_waits_for_a_live_task_after_the_tasks_of_closed_loops_were_forgotten() -> None:
    """With the stale task still registered, the drain's ``gather`` raises and returns before the live task is done."""
    stale = await asyncio.to_thread(_task_left_pending_on_a_closed_loop)
    track_background_task(stale)

    async def finish_soon() -> None:
        await asyncio.sleep(0.05)

    live = asyncio.create_task(finish_soon())
    track_background_task(live)

    forget_tasks_of_closed_loops()
    await wait_all_background_tasks(timeout_seconds=5)

    assert live.done()


# The next two tests are a pair: the first leaves the job ledger bound the way a run that started jobs does, and the
# second, which runs right after it, finds the ledger unbound only while the plugin unbinds it after every test.
def test_a_run_that_started_jobs_leaves_the_job_ledger_bound(tmp_path: Path) -> None:
    configure_background_job_store(tmp_path / "background_jobs.db")

    assert get_background_job_store() is not None


def test_the_test_after_it_finds_no_job_ledger_bound() -> None:
    assert get_background_job_store() is None


# Another pair: the first binds the workspace root the way a synchronous fixture does, in the thread's own context where
# nothing releases it; the second finds no root bound.
def test_a_synchronous_fixture_leaves_the_workspace_root_bound(tmp_path: Path) -> None:
    bind_workspace_storage_root(tmp_path)

    assert workspace_storage_fs_root_strict() == tmp_path.resolve()


def test_the_test_after_it_finds_no_workspace_root_bound() -> None:
    with pytest.raises(RuntimeError):
        workspace_storage_fs_root_strict()


# Another pair: the first starts uvicorn with its default logging config, which changes its loggers; the second finds
# them as they were before the first ran.
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
_uvicorn_state_before_the_first: list[list[tuple[list[logging.Handler], int, bool]]] = []


def _uvicorn_logger_state() -> list[tuple[list[logging.Handler], int, bool]]:
    loggers = map(logging.getLogger, _UVICORN_LOGGERS)
    return [(logger.handlers[:], logger.level, logger.propagate) for logger in loggers]


def test_starting_uvicorn_with_its_default_logging_changes_its_loggers() -> None:
    before = _uvicorn_logger_state()
    _uvicorn_state_before_the_first.append(before)

    uvicorn.Config("app.main:app")

    assert _uvicorn_logger_state() != before


def test_the_test_after_it_finds_the_uvicorn_loggers_as_they_were() -> None:
    if not _uvicorn_state_before_the_first:
        pytest.skip("the test before it did not run")

    assert _uvicorn_logger_state() == _uvicorn_state_before_the_first[-1]


# Another pair: the first leaves a manual compaction run in the process-wide registry, the second finds the registry empty.
def test_a_test_leaves_a_compaction_run_in_the_registry() -> None:
    run = CompactRun(chat_id="chat-1", focus_topic="")
    compact_run._runs[run.run_id] = run

    assert get_compact_run("chat-1", run.run_id) is run


def test_the_test_after_it_finds_the_compaction_registry_empty() -> None:
    assert compact_run._runs == {}


# Another pair: the first runs as a sandbox, which the deploy mode and the capabilities derived from it keep for the rest
# of the process; the second, whose environment names the local mode, finds the local mode.
def test_a_test_that_ran_as_a_sandbox_leaves_the_deploy_mode_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "sandbox")

    assert get_deploy_mode() is DeployMode.SANDBOX
    assert get_deployment_capabilities().uses_cp_entitlements is True


def test_the_test_after_it_finds_the_deploy_mode_its_environment_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "local")

    assert get_deploy_mode() is DeployMode.LOCAL
    assert get_deployment_capabilities().uses_cp_entitlements is False


def test_the_deploy_mode_is_forgotten_on_both_sides_of_a_block(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "sandbox")
    assert get_deploy_mode() is DeployMode.SANDBOX
    monkeypatch.setenv("DEPLOY_MODE", "local")
    assert get_deploy_mode() is DeployMode.SANDBOX
    assert get_deployment_capabilities().uses_cp_entitlements is True

    with deploy_mode_forgotten():
        assert get_deploy_mode() is DeployMode.LOCAL
        assert get_deployment_capabilities().uses_cp_entitlements is False
        monkeypatch.setenv("DEPLOY_MODE", "sandbox")
        assert get_deploy_mode() is DeployMode.LOCAL

    assert get_deploy_mode() is DeployMode.SANDBOX
    assert get_deployment_capabilities().uses_cp_entitlements is True


def test_the_deploy_mode_is_forgotten_after_a_block_that_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "sandbox")

    def run_block() -> None:
        with deploy_mode_forgotten():
            assert get_deploy_mode() is DeployMode.SANDBOX
            raise RuntimeError("the block failed")

    with pytest.raises(RuntimeError, match="the block failed"):
        run_block()

    monkeypatch.setenv("DEPLOY_MODE", "local")
    assert get_deploy_mode() is DeployMode.LOCAL


def test_a_plain_function_in_the_place_of_the_cached_deploy_mode_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy_mode, "get_deploy_mode", lambda: DeployMode.SANDBOX)

    with deploy_mode_forgotten():
        assert deploy_mode.get_deploy_mode() is DeployMode.SANDBOX
