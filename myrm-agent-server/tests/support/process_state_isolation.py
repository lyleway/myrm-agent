"""Autouse plugin: process-wide singletons that tests mutate are reset around every test.

Each fixture undoes state that outlives a test through a module-level singleton, which would otherwise make the
outcome of a test depend on which tests ran before it in the same worker process. Every reset does nothing until
the suite has imported the singleton's module.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import pytest


def _forget_event_history() -> None:
    module = sys.modules.get("app.services.event.app_event_bus")
    if module is None or module._bus is None:
        return
    module._bus._backlogs.clear()
    module._bus._last_event_key.clear()


@pytest.fixture(autouse=True)
def _isolate_event_bus_history() -> Iterator[None]:
    """``PubSubBus`` replays each topic's backlog to a new subscriber and drops an event identical to the previous
    one on its topic: without a reset a test reads events an earlier test published, or never sees its own because
    it repeats the one before."""
    _forget_event_history()
    yield
    _forget_event_history()


def forget_tasks_of_closed_loops() -> None:
    """Drop every tracked background task whose event loop is closed: such a task can never finish."""
    module = sys.modules.get("myrm_agent_harness.agent.skill_agent.context")
    if module is None:
        return
    # A snapshot, because the done callbacks of tasks on live loops discard from the set while this runs.
    stale = [task for task in list(module._background_tasks) if task.get_loop().is_closed()]
    module._background_tasks.difference_update(stale)


@pytest.fixture(autouse=True)
def _isolate_background_task_registry() -> Iterator[None]:
    """The harness drains its registry of tracked background tasks with one ``gather``, which raises for a task of
    another loop ("The future belongs to a different loop") and so ends the drain for the tasks that are still alive.
    The cleanup tasks of a streamed agent turn can still be pending when the loop of its TestClient closes; they stay
    in the registry for the rest of the process, and the kanban tests that drain it stop waiting for their own
    operations."""
    forget_tasks_of_closed_loops()
    yield
    forget_tasks_of_closed_loops()


@pytest.fixture(autouse=True)
def _isolate_agent_gateway_drain() -> Iterator[None]:
    """A test that drains the agent gateway (shutdown API, lifespan teardown) would leave it rejecting every agent
    turn of the tests that follow with ``AgentDrainingError``."""
    yield
    module = sys.modules.get("app.services.agent.gateway")
    if module is not None and module._gateway is not None:
        module._gateway.cancel_drain()


@pytest.fixture(autouse=True)
def _isolate_goal_registry() -> Iterator[None]:
    """A turn gives back the goal provider it registered when it ends, and a test that registers one without running
    a turn to its end would leave it registered: it would show in the active-goal endpoints and counts of the tests
    that follow."""
    yield
    module = sys.modules.get("app.services.agent.goals.goal_registry")
    if module is None:
        return
    for session_id in module.GoalRegistry.session_ids():
        provider = module.GoalRegistry.get_provider(session_id)
        if provider is not None:
            module.GoalRegistry.unregister(session_id, provider)


@pytest.fixture(autouse=True)
def _isolate_task_metrics_registry() -> Iterator[None]:
    """Task metrics are kept per chat id in a process-wide registry, and tests share ids such as ``chat-1``: the
    archive refetch events one test leaves behind would exhaust the per-task restore budget of the next test that
    restores the same path."""
    yield
    module = sys.modules.get("myrm_agent_harness.agent.context_management.tracking.task_metrics_registry")
    if module is not None:
        for chat_id in module.get_all_active_metrics():
            module.clear_task_metrics(chat_id)


@pytest.fixture(autouse=True)
def _isolate_compact_runs() -> Iterator[None]:
    """Manual compaction runs are kept in a process-wide registry, and tests share chat ids such as ``chat-1``: a run
    one test leaves going would be joined by the next test that compacts the same chat."""
    yield
    module = sys.modules.get("app.services.chat.compact.run")
    if module is not None:
        module._runs.clear()


@pytest.fixture(autouse=True)
def _isolate_settings_singleton() -> Iterator[None]:
    """``get_settings`` builds a new object after its cache is cleared, and the one every module imported as
    ``settings`` stays the old one: a test that patches ``settings`` would then not reach code that calls
    ``get_settings()``. The singleton goes back to being the imported object after each test."""
    yield
    module = sys.modules.get("app.config.settings.singleton")
    if module is None:
        return
    module.get_settings.cache_clear()
    with patch.object(module, "AppSettings", return_value=module.settings):
        module.get_settings()


def _forget_deploy_mode() -> None:
    """Drop the deploy mode and the capabilities derived from it, so the next ask reads the environment again."""
    for module_name, function_name in (
        ("app.config.deploy_mode", "get_deploy_mode"),
        ("app.platform_utils.deployment_capabilities", "get_deployment_capabilities"),
    ):
        function = getattr(sys.modules.get(module_name), function_name, None)
        # A test may have put a plain function in the place of the cached one, which holds nothing to drop.
        cache_clear = getattr(function, "cache_clear", None)
        if cache_clear is not None:
            cache_clear()


@contextmanager
def deploy_mode_forgotten() -> Iterator[None]:
    """Run a block with no deploy mode, and none of the capabilities derived from it, kept on either side of it."""
    _forget_deploy_mode()
    try:
        yield
    finally:
        _forget_deploy_mode()


@pytest.fixture(autouse=True)
def _isolate_deploy_mode() -> Iterator[None]:
    """The deploy mode is read from the environment once and kept, with the capabilities derived from it, for the rest
    of the process, and a test that sets ``DEPLOY_MODE`` undoes the variable but not what was already kept: a sandbox
    left behind would make every test after it in the same worker run as a sandbox, and an agent one of them builds
    would come without its delegation tools because the entitlements of a sandbox cannot be fetched."""
    with deploy_mode_forgotten():
        yield


def forget_workspace_storage_root() -> None:
    """Unbind the workspace storage root of the thread's own context."""
    module = sys.modules.get("myrm_agent_harness.toolkits.code_execution.workspace.storage_root_bind")
    if module is not None:
        module._workspace_storage_fs_root.set(None)


def forget_background_job_store() -> None:
    """Unbind the process-wide background job ledger, so the next ask binds it again from the run it comes from."""
    module = sys.modules.get("myrm_agent_harness.agent.meta_tools.bash._background.job_store")
    if module is not None:
        module.reset_background_job_store_for_tests()


@pytest.fixture(autouse=True)
def _isolate_workspace_root_and_job_ledger() -> Iterator[None]:
    """The first ask for the job ledger binds it, for the rest of the process, to the workspace root of the run that
    asked, and the jobs that run started stay in it: a later test that lists the jobs of its own registry then reads
    the rows of tests that ran before it. A synchronous fixture or test runs in the thread's own context, so a root
    it binds and never releases stays bound for every test after it, and each of them binds the ledger to that root
    again."""
    yield
    forget_workspace_storage_root()
    forget_background_job_store()


_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture(autouse=True)
def _isolate_uvicorn_loggers() -> Iterator[None]:
    """``uvicorn.Config`` installs uvicorn's own logging config unless it is given ``log_config=None``: handlers that
    print to stderr without the redaction of the root handler, and ``propagate = False``. A test that starts uvicorn
    would leave that for the rest of the process, and a line any later test logs through uvicorn would skip the
    application's logging setup."""
    saved = [(logger, logger.handlers[:], logger.level, logger.propagate) for logger in map(logging.getLogger, _UVICORN_LOGGERS)]
    yield
    for logger, handlers, level, propagate in saved:
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate
