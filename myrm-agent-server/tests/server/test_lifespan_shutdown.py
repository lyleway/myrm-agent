"""The shutdown stops every component in order, and one that cannot be stopped never keeps the rest from being stopped.

[INPUT]
- app.server.lifespan.shutdown (POS: graceful shutdown of the server lifespan)
- app.server.lifespan.state (POS: process-wide startup state shared by the lifespan phases)

[OUTPUT]
- Coverage that every component is stopped exactly once, that the boot's background start is cancelled first and the
  curtain and wake work stop before the drain, that the manual-compaction drain overlaps the gateway drain and both end
  before the components stop, that the model transport closes after the components and before the database flush, that a
  stage or component that fails is logged while the rest still runs, and how the database is checkpointed, disposed and
  backed up

[POS]
Server tests. ``_shutdown`` is glue over some forty components, so each test replaces every one of them with a stand-in
that notes when it was stopped and checks what the glue itself owns: the order, the overlap, the isolation of failures and
the final flush.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from app.server.lifespan import shutdown as lifespan_shutdown
from app.server.lifespan import state

_TRUNCATE = "PRAGMA wal_checkpoint(TRUNCATE)"
_PASSIVE = "PRAGMA wal_checkpoint(PASSIVE)"

# Every stop function the module imports by name. All of them are replaced, so a component added later under the same
# naming is stood in for too instead of being stopped for real.
_IMPORTED_STOPS = tuple(
    name
    for name, value in vars(lifespan_shutdown).items()
    if name.startswith(("stop_", "safe_", "shutdown_")) and callable(value)
)

# The stand-ins for what ``_shutdown`` reaches through imports made when it runs, by the event each one notes.
_REACHED_AT_STOP = (
    "curtain_watcher",
    "usage_limit_daemon",
    "wake_reporter",
    "gateway_drain",
    "tunnel",
    "frontend",
    "context_cleanup",
    "branch_watcher",
    "curator",
    "nightly_review",
    "harness_bridge",
    "mcp",
    "extract_retry_worker",
    "webhook",
)
_EVERYTHING = {*_IMPORTED_STOPS, *_REACHED_AT_STOP, "background_start_cancelled", "engine_disposed", "backup"}

# The stages of the shutdown, in the order they follow one another; an event of no stage here is one of the components
# stopped together.
_COMPONENTS = 3
_PHASES = {
    "background_start_cancelled": 0,
    "curtain_watcher": 0,
    "usage_limit_daemon": 0,
    "wake_reporter": 0,
    "gateway_drain": 1,
    "safe_drain_compact_runs": 1,
    "tunnel": 2,
    "frontend": 2,
    "context_cleanup": 2,
    "branch_watcher": 2,
    "curator": 2,
    "nightly_review": 2,
    "safe_close_model_transport": 4,
    "engine_disposed": 5,
    "backup": 5,
}


class _World:
    """What ``_shutdown`` stops: stand-ins that note, in ``events``, when they were stopped and fail when told to."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.statements: list[str] = []
        self.failing: dict[str, Exception] = {}
        self.truncate_fails = False
        self.checkpoint_unavailable = False
        self.gateway = SimpleNamespace(is_draining=False, begin_drain=self.stopper("gateway_drain"))
        self.backup_manager: SimpleNamespace | None = SimpleNamespace(create_backup=self.noted("backup"))
        self.engine = SimpleNamespace(begin=self._begin, dispose=self.stopper("engine_disposed"))

    def _note(self, event: str) -> None:
        self.events.append(event)
        if (error := self.failing.get(event)) is not None:
            raise error

    def stopper(self, event: str) -> Callable[..., Awaitable[None]]:
        async def stop(*_: object) -> None:
            self._note(event)

        return stop

    def noted(self, event: str) -> Callable[[], None]:
        def stop() -> None:
            self._note(event)

        return stop

    @asynccontextmanager
    async def _begin(self) -> AsyncIterator[SimpleNamespace]:
        if self.checkpoint_unavailable:
            raise RuntimeError("database is busy")
        yield SimpleNamespace(exec_driver_sql=self._execute)

    async def _execute(self, statement: str) -> None:
        self.statements.append(statement)
        if statement == _TRUNCATE and self.truncate_fails:
            raise RuntimeError("database is locked")

    def application(self) -> FastAPI:
        application = FastAPI()
        application.state.frontend_launcher = SimpleNamespace(stop=self.noted("frontend"))
        return application


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    stand_ins = _World()
    for name in _IMPORTED_STOPS:
        monkeypatch.setattr(lifespan_shutdown, name, stand_ins.stopper(name))
    monkeypatch.setattr(lifespan_shutdown, "cancel_scheduled_background_work", stand_ins.noted("background_start_cancelled"))

    def reached(target: str, stand_in: object) -> None:
        monkeypatch.setattr(target, stand_in)

    reached("app.services.locked_use.unattended.stop_unattended_curtain_watcher", stand_ins.stopper("curtain_watcher"))
    reached(
        "app.services.agent.goals.usage_limit_resume.get_usage_limit_wake_daemon",
        lambda: SimpleNamespace(stop=stand_ins.stopper("usage_limit_daemon")),
    )
    reached(
        "app.services.sandbox_wake.get_wake_schedule_reporter",
        lambda: SimpleNamespace(stop=stand_ins.stopper("wake_reporter")),
    )
    reached("app.services.agent.gateway.get_agent_gateway", lambda: stand_ins.gateway)
    reached("app.remote_access.tunnel_manager.get_tunnel_manager", lambda: SimpleNamespace(shutdown=stand_ins.stopper("tunnel")))
    reached("app.services.agent.goals.goal_branch_stash.stop_branch_watcher", stand_ins.noted("branch_watcher"))
    reached("app.core.skills.curator.service.stop_curator_background_task", stand_ins.noted("curator"))
    reached("app.services.skills.nightly_review.service.stop_nightly_review_task", stand_ins.noted("nightly_review"))
    reached("app.lifecycle.harness_bridge.stop_harness_bridge", lambda: stand_ins.stopper("harness_bridge")())
    reached("app.api.mcp.shutdown_mcp_endpoint", stand_ins.stopper("mcp"))
    reached(
        "app.services.memory.extract_retry.extract_retry_worker.extract_retry_worker",
        SimpleNamespace(stop=stand_ins.stopper("extract_retry_worker")),
    )
    reached(
        "app.services.webhook.lifecycle_webhook_service.LifecycleOutboundWebhookService.get_instance",
        lambda: SimpleNamespace(stop=stand_ins.stopper("webhook")),
    )
    reached("app.platform_utils.get_database_engine", lambda: stand_ins.engine)
    reached("app.database.operations.backup.get_sqlite_backup_manager", lambda: stand_ins.backup_manager)
    monkeypatch.setattr(state, "_context_cleanup_scheduler_instance", SimpleNamespace(stop=stand_ins.stopper("context_cleanup")))
    monkeypatch.setattr(state, "_checkpointer_cleanup", None)
    return stand_ins


async def _shut_down(world: _World) -> None:
    """Run the shutdown; one that waits for itself (two drains that do not overlap) fails here instead of hanging."""
    await asyncio.wait_for(lifespan_shutdown._shutdown(world.application()), timeout=5.0)


@pytest.mark.asyncio
async def test_every_component_is_stopped_exactly_once(world: _World) -> None:
    await _shut_down(world)

    assert sorted(world.events) == sorted(_EVERYTHING)


@pytest.mark.asyncio
async def test_the_stages_follow_one_another_and_the_boots_background_start_is_cancelled_first(world: _World) -> None:
    await _shut_down(world)

    phases = [_PHASES.get(event, _COMPONENTS) for event in world.events]
    assert phases == sorted(phases), world.events
    assert world.events[0] == "background_start_cancelled"


@pytest.mark.asyncio
async def test_the_compaction_drain_overlaps_the_gateway_drain_and_both_end_before_the_components_stop(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    compactions_waiting, gateway_waiting = asyncio.Event(), asyncio.Event()

    async def drain_compactions() -> None:
        compactions_waiting.set()
        await gateway_waiting.wait()
        world.events.append("safe_drain_compact_runs")

    async def drain_gateway() -> None:
        gateway_waiting.set()
        await compactions_waiting.wait()
        world.events.append("gateway_drain")

    monkeypatch.setattr(lifespan_shutdown, "safe_drain_compact_runs", drain_compactions)
    world.gateway.begin_drain = drain_gateway

    await _shut_down(world)

    phases = [_PHASES.get(event, _COMPONENTS) for event in world.events]
    assert phases == sorted(phases), world.events
    assert sorted(world.events) == sorted(_EVERYTHING)


@pytest.mark.asyncio
async def test_a_gateway_that_is_already_draining_is_not_asked_again(world: _World) -> None:
    world.gateway.is_draining = True

    await _shut_down(world)

    assert sorted(world.events) == sorted(_EVERYTHING - {"gateway_drain"})


@pytest.mark.parametrize(
    ("event", "message"),
    [
        ("curtain_watcher", "Unattended curtain watcher stop failed"),
        ("usage_limit_daemon", "Usage-limit wake daemon stop failed"),
        ("wake_reporter", "Wake schedule reporter stop failed"),
        ("gateway_drain", "Agent gateway drain failed"),
        ("tunnel", "Tunnel shutdown failed"),
        ("frontend", "Frontend stop failed"),
        ("context_cleanup", "Context cleanup task stop failed"),
        ("branch_watcher", "Branch watcher stop failed"),
        ("curator", "Curator background task stop failed"),
        ("nightly_review", "Nightly review task stop failed"),
    ],
)
@pytest.mark.asyncio
async def test_a_stage_that_fails_is_logged_and_the_rest_of_the_shutdown_still_runs(
    world: _World, caplog: pytest.LogCaptureFixture, event: str, message: str
) -> None:
    world.failing[event] = RuntimeError("it broke")

    with caplog.at_level(logging.ERROR, logger=state.logger.name):
        await _shut_down(world)

    assert f"[Shutdown] {message}: it broke" in caplog.text
    assert sorted(world.events) == sorted(_EVERYTHING)


@pytest.mark.asyncio
async def test_a_component_that_fails_to_stop_is_logged_and_the_others_are_still_stopped(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    world.failing["stop_kanban_dispatchers"] = RuntimeError("dispatcher stuck")
    world.failing["mcp"] = RuntimeError("endpoint stuck")

    with caplog.at_level(logging.ERROR, logger=state.logger.name):
        await _shut_down(world)

    assert "[Shutdown] Component stop failed: dispatcher stuck" in caplog.text
    assert "[Shutdown] Component stop failed: endpoint stuck" in caplog.text
    assert sorted(world.events) == sorted(_EVERYTHING)


@pytest.mark.asyncio
async def test_a_server_without_the_harness_bridge_still_shuts_down(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "app.lifecycle.harness_bridge", None)

    await _shut_down(world)

    assert sorted(world.events) == sorted(_EVERYTHING - {"harness_bridge"})


@pytest.mark.asyncio
async def test_the_database_is_checkpointed_then_disposed_then_backed_up(world: _World) -> None:
    await _shut_down(world)

    assert world.statements == [_TRUNCATE]
    assert world.events[-2:] == ["engine_disposed", "backup"]


@pytest.mark.asyncio
async def test_a_truncate_checkpoint_that_cannot_run_falls_back_to_a_passive_one(world: _World) -> None:
    world.truncate_fails = True

    await _shut_down(world)

    assert world.statements == [_TRUNCATE, _PASSIVE]
    assert world.events[-2:] == ["engine_disposed", "backup"]


@pytest.mark.asyncio
async def test_a_checkpoint_that_cannot_start_is_a_warning_and_the_engine_is_still_disposed(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    world.checkpoint_unavailable = True

    with caplog.at_level(logging.WARNING, logger=state.logger.name):
        await _shut_down(world)

    assert "[Shutdown] Database WAL checkpoint failed (ignoring): database is busy" in caplog.text
    assert world.statements == []
    assert world.events[-2:] == ["engine_disposed", "backup"]


@pytest.mark.asyncio
async def test_without_a_backup_manager_nothing_is_backed_up(world: _World) -> None:
    world.backup_manager = None

    await _shut_down(world)

    assert world.events[-1] == "engine_disposed"
    assert "backup" not in world.events


@pytest.mark.asyncio
async def test_a_backup_that_fails_is_logged_and_the_shutdown_ends(world: _World, caplog: pytest.LogCaptureFixture) -> None:
    world.failing["backup"] = RuntimeError("disk full")

    with caplog.at_level(logging.ERROR, logger=state.logger.name):
        await _shut_down(world)

    assert "[Shutdown] Database backup failed: disk full" in caplog.text
    assert world.events[-1] == "backup"
