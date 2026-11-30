"""Tests for the turn-level snapshot of SnapshotInterceptor.

``begin_turn`` takes the turn's restore point in the background. Every action (shell command, Python run, file
write or delete) then finds it done or waits for what is left of it, and takes one itself only when the turn was not
begun. No action is judged by its text. The ``snapshot_created`` event goes out after the snapshot is stored, and only
for a new restore point.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import scoped_message_id

from app.services.checkpoint import snapshot_service
from app.services.checkpoint.snapshot_service import SnapshotInterceptor

_WORKSPACE = "/tmp/ws"


def _use_store(interceptor: SnapshotInterceptor, **take_snapshot: object) -> AsyncMock:
    store = AsyncMock()
    store.take_snapshot = AsyncMock(**take_snapshot)
    interceptor._store = store
    return store


async def _settle(interceptor: SnapshotInterceptor) -> None:
    """Wait for the snapshots ``begin_turn`` started."""
    await asyncio.gather(*interceptor._background_snapshots)


async def _until(condition: Callable[[], bool]) -> None:
    """Wait for ``condition``; the snapshot it watches belongs to no task the test holds."""
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.005)


async def _act(interceptor: SnapshotInterceptor, action_type: str = "bash", turn_id: str = "turn-1") -> None:
    """Report an action of ``turn_id`` the way the harness does, with the turn's message id bound."""
    with scoped_message_id(turn_id):
        await interceptor.before_action(_WORKSPACE, action_type, {"session_id": "chat-1"})


# ---------------------------------------------------------------------------
# 1. begin_turn
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_begin_turn_returns_at_once_and_takes_the_snapshot_in_the_background(
    interceptor: SnapshotInterceptor,
) -> None:
    store = _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock) as emit:
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        store.take_snapshot.assert_not_awaited()
        await _settle(interceptor)

    store.take_snapshot.assert_awaited_once_with(
        working_dir=_WORKSPACE, trigger=SnapshotTrigger.TURN_START, metadata={"agent_id": "agent-1"}
    )
    emit.assert_awaited_once_with("chat-1", "turn_start", "agent-1")
    assert (_WORKSPACE, "turn-1") in interceptor._snapshotted_turns


@pytest.mark.asyncio
async def test_begin_turn_keeps_its_task_until_the_snapshot_is_done(interceptor: SnapshotInterceptor) -> None:
    _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        assert len(interceptor._background_snapshots) == 1
        await _settle(interceptor)
        await asyncio.sleep(0)

    assert not interceptor._background_snapshots


@pytest.mark.asyncio
async def test_begin_turn_does_nothing_for_a_turn_that_is_already_snapshotted(interceptor: SnapshotInterceptor) -> None:
    store = _use_store(interceptor, return_value="snap-1")
    interceptor._mark_turn_snapshotted((_WORKSPACE, "turn-1"))

    interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
    await _settle(interceptor)

    store.take_snapshot.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("workspace", ["/etc", "/dev"])
async def test_begin_turn_skips_a_workspace_the_privacy_ladder_blocks_without_raising(
    interceptor: SnapshotInterceptor, workspace: str
) -> None:
    store = _use_store(interceptor, return_value="snap-1")

    interceptor.begin_turn("chat-1", workspace, "turn-1", "agent-1")
    await _settle(interceptor)

    store.take_snapshot.assert_not_awaited()


# ---------------------------------------------------------------------------
# 2. The actions of a turn
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("action_type", ["bash", "python", "file_write", "file_delete"])
async def test_the_actions_of_a_begun_turn_take_no_snapshot_of_their_own(
    interceptor: SnapshotInterceptor, action_type: str
) -> None:
    store = _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        await _settle(interceptor)
        await _act(interceptor, action_type)

    store.take_snapshot.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_action_that_arrives_while_the_turn_snapshot_runs_waits_for_it(
    interceptor: SnapshotInterceptor,
) -> None:
    started, release = asyncio.Event(), asyncio.Event()
    taken: list[str] = []

    async def take_snapshot(**_kwargs: object) -> str:
        taken.append("snapshot")
        started.set()
        await release.wait()
        return "snap-1"

    interceptor._store = AsyncMock(take_snapshot=take_snapshot)

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        await started.wait()
        with scoped_message_id("turn-1"):
            action = asyncio.create_task(interceptor.before_action(_WORKSPACE, "bash", {"session_id": "chat-1"}))

        finished, _ = await asyncio.wait({action}, timeout=0.1)
        assert not finished, "the action ran ahead of the restore point it needs"

        release.set()
        await asyncio.wait_for(action, timeout=2)

    assert taken == ["snapshot"]


@pytest.mark.asyncio
async def test_a_slow_snapshot_delays_an_action_by_the_wait_and_still_gets_stored(
    interceptor: SnapshotInterceptor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The action runs once the wait is over; the restore point is not cancelled with the wait."""
    monkeypatch.setattr(snapshot_service, "_ACTION_WAIT_S", 0.05)
    release = asyncio.Event()
    stored: list[str] = []

    async def take_snapshot(**_kwargs: object) -> str:
        await release.wait()
        stored.append("snapshot")
        return "snap-1"

    interceptor._store = AsyncMock(take_snapshot=take_snapshot)

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock) as emit:
        await asyncio.wait_for(_act(interceptor), timeout=2)
        assert not stored, "the action waited for a snapshot that was still running"

        release.set()
        await _until(lambda: (_WORKSPACE, "turn-1") in interceptor._snapshotted_turns)

    assert stored == ["snapshot"]
    emit.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_turn_that_did_not_begin_gets_its_snapshot_at_the_first_action(interceptor: SnapshotInterceptor) -> None:
    store = _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await _act(interceptor, "python")
        await _act(interceptor, "bash")

    store.take_snapshot.assert_awaited_once()
    assert store.take_snapshot.call_args.kwargs["trigger"] is SnapshotTrigger.EXECUTE_TERMINAL


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["ls", "git status", "python build.py", "make clean", "rm -rf build"])
async def test_every_command_gets_the_turn_snapshot_whatever_it_says(interceptor: SnapshotInterceptor, command: str) -> None:
    store = _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        with scoped_message_id("turn-1"):
            await interceptor.before_action(
                _WORKSPACE, "bash", {"session_id": "chat-1", "command": command, "external_effects": []}
            )

    store.take_snapshot.assert_awaited_once()


# ---------------------------------------------------------------------------
# 3. A snapshot that fails or is refused
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failed_turn_snapshot_is_tried_again_by_the_next_action(interceptor: SnapshotInterceptor) -> None:
    store = _use_store(interceptor, side_effect=[RuntimeError("git failed"), "snap-1"])

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        await _settle(interceptor)
        await _act(interceptor)

    assert store.take_snapshot.await_count == 2


@pytest.mark.asyncio
async def test_a_workspace_the_store_refuses_is_not_asked_again_within_the_turn(
    interceptor: SnapshotInterceptor,
) -> None:
    """The refusal is the same for every ask, and the file walk behind it is not free."""
    store = _use_store(interceptor, side_effect=ValueError("Workspace exceeds file count limit"))

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock) as emit:
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        await _settle(interceptor)
        await _act(interceptor)
        await _act(interceptor, "python")

    assert store.take_snapshot.await_count == 1
    emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_refused_workspace_is_asked_again_by_the_next_turn(interceptor: SnapshotInterceptor) -> None:
    store = _use_store(interceptor, side_effect=ValueError("Workspace exceeds file count limit"))

    interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
    await _settle(interceptor)
    interceptor.begin_turn("chat-1", _WORKSPACE, "turn-2", "agent-1")
    await _settle(interceptor)

    assert store.take_snapshot.await_count == 2


# ---------------------------------------------------------------------------
# 4. The snapshot_created event
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_event_goes_out_after_the_snapshot_is_stored(interceptor: SnapshotInterceptor) -> None:
    steps: list[str] = []

    async def take_snapshot(**_kwargs: object) -> str:
        steps.append("stored")
        return "snap-1"

    async def emit(*_args: object) -> None:
        steps.append("event")

    interceptor._store = AsyncMock(take_snapshot=take_snapshot)
    with patch.object(interceptor, "_emit_snapshot_event", side_effect=emit):
        await interceptor._safe_snapshot_with_lock(_WORKSPACE, "bash", "c", "a", "t", (_WORKSPACE, "t"), {})

    assert steps == ["stored", "event"]


@pytest.mark.asyncio
async def test_a_workspace_unchanged_since_the_last_restore_point_raises_no_event(
    interceptor: SnapshotInterceptor,
) -> None:
    """The store hands back the last snapshot's id when nothing changed, so the second and third ask are no news."""
    _use_store(interceptor, side_effect=["snap-1", "snap-1", "snap-2"])

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock) as emit:
        for turn in ("t1", "t2", "t3"):
            await interceptor._safe_snapshot_with_lock(_WORKSPACE, "bash", "c", "a", turn, (_WORKSPACE, turn), {})

    assert emit.await_count == 2


@pytest.mark.asyncio
async def test_each_workspace_has_its_own_last_restore_point(interceptor: SnapshotInterceptor) -> None:
    _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock) as emit:
        for workspace in ("/ws/a", "/ws/b"):
            await interceptor._safe_snapshot_with_lock(workspace, "bash", "c", "a", "t", (workspace, "t"), {})

    assert emit.await_count == 2


@pytest.mark.asyncio
async def test_a_failed_snapshot_raises_no_event(interceptor: SnapshotInterceptor) -> None:
    _use_store(interceptor, side_effect=RuntimeError("git failed"))

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock) as emit:
        await interceptor._safe_snapshot_with_lock(_WORKSPACE, "bash", "c", "a", "t", (_WORKSPACE, "t"), {})

    emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_last_restore_points_are_bounded(interceptor: SnapshotInterceptor, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snapshot_service, "_MAX_CACHED_WORKSPACES", 3)
    _use_store(interceptor, return_value="snap-1")
    workspaces = [f"/ws/{i}" for i in range(8)]

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        for workspace in workspaces:
            await interceptor._safe_snapshot_with_lock(workspace, "bash", "c", "a", "t", (workspace, "t"), {})

    assert list(interceptor._last_snapshot_ids) == workspaces[-3:]
