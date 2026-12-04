"""Tests for how SnapshotInterceptor attributes the external effects of a turn to its restore point.

The restore point is stored at the start of the turn and cannot be amended, so the effects the turn's actions report go to
the effect ledger under the restore point's id: at once when the restore point is stored, after it lands when the action
arrived first, and nowhere when the store refused the workspace.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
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
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.005)


async def _act(interceptor: SnapshotInterceptor, effects: Sequence[str], turn_id: str = "turn-1") -> None:
    """Report a shell command of ``turn_id`` that reached for ``effects``, the way the harness does."""
    with scoped_message_id(turn_id):
        await interceptor.before_action(
            _WORKSPACE, "bash", {"session_id": "chat-1", "command": "cmd", "external_effects": list(effects)}
        )


@pytest.mark.asyncio
async def test_effects_reported_after_the_turn_snapshot_land_on_it(interceptor: SnapshotInterceptor) -> None:
    _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        await _settle(interceptor)
        await _act(interceptor, ["network_mutation"])

    assert interceptor._ledger.get("snap-1") == ("network_mutation",)


@pytest.mark.asyncio
async def test_a_turn_that_did_not_begin_records_on_the_snapshot_its_first_action_takes(
    interceptor: SnapshotInterceptor,
) -> None:
    _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await _act(interceptor, ["database"])

    assert interceptor._ledger.get("snap-1") == ("database",)


@pytest.mark.asyncio
async def test_every_action_of_the_turn_adds_its_effects(interceptor: SnapshotInterceptor) -> None:
    store = _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await _act(interceptor, ["database"])
        await _act(interceptor, [])
        await _act(interceptor, ["database", "publish"])

    store.take_snapshot.assert_awaited_once()
    assert interceptor._ledger.get("snap-1") == ("database", "publish")


@pytest.mark.asyncio
async def test_effects_that_arrive_before_the_snapshot_is_stored_are_recorded_when_it_lands(
    interceptor: SnapshotInterceptor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The action does not wait past the limit, so its effects wait for the restore point instead."""
    monkeypatch.setattr(snapshot_service, "_ACTION_WAIT_S", 0.05)
    release = asyncio.Event()

    async def take_snapshot(**_kwargs: object) -> str:
        await release.wait()
        return "snap-1"

    interceptor._store = AsyncMock(take_snapshot=take_snapshot)

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await asyncio.wait_for(_act(interceptor, ["database"]), timeout=2)
        assert interceptor._ledger.get("snap-1") == ()

        release.set()
        await _until(lambda: interceptor._ledger.get("snap-1") == ("database",))

    assert not interceptor._pending_effects


@pytest.mark.asyncio
async def test_the_effects_of_a_turn_the_store_refused_are_dropped(interceptor: SnapshotInterceptor) -> None:
    _use_store(interceptor, side_effect=ValueError("Workspace exceeds file count limit"))

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        interceptor.begin_turn("chat-1", _WORKSPACE, "turn-1", "agent-1")
        await _settle(interceptor)
        await _act(interceptor, ["database"])

    assert not interceptor._pending_effects
    assert not interceptor._turn_snapshot_ids
    assert interceptor._ledger.get("snap-1") == ()


@pytest.mark.asyncio
async def test_held_effects_are_dropped_when_the_slow_snapshot_is_then_refused(
    interceptor: SnapshotInterceptor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(snapshot_service, "_ACTION_WAIT_S", 0.05)
    release = asyncio.Event()

    async def take_snapshot(**_kwargs: object) -> str:
        await release.wait()
        raise ValueError("Workspace exceeds file count limit")

    interceptor._store = AsyncMock(take_snapshot=take_snapshot)

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await asyncio.wait_for(_act(interceptor, ["database"]), timeout=2)
        assert interceptor._pending_effects

        release.set()
        await _until(lambda: (_WORKSPACE, "turn-1") in interceptor._snapshotted_turns)

    assert not interceptor._pending_effects


@pytest.mark.asyncio
async def test_effects_held_for_a_snapshot_that_failed_wait_for_the_retry(interceptor: SnapshotInterceptor) -> None:
    _use_store(interceptor, side_effect=[RuntimeError("git failed"), "snap-1"])

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await _act(interceptor, ["database"])
        assert interceptor._ledger.get("snap-1") == ()
        await _act(interceptor, [])

    assert interceptor._ledger.get("snap-1") == ("database",)


@pytest.mark.asyncio
async def test_a_restore_point_two_turns_share_carries_the_effects_of_both(interceptor: SnapshotInterceptor) -> None:
    """A workspace unchanged since the last restore point gets that one back, so both turns start from it."""
    _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await _act(interceptor, ["database"], turn_id="turn-1")
        await _act(interceptor, ["publish"], turn_id="turn-2")

    assert interceptor._ledger.get("snap-1") == ("database", "publish")


@pytest.mark.asyncio
async def test_a_turn_without_effects_leaves_the_ledger_alone(interceptor: SnapshotInterceptor, tmp_path: Path) -> None:
    _use_store(interceptor, return_value="snap-1")

    with patch.object(interceptor, "_emit_snapshot_event", new_callable=AsyncMock):
        await _act(interceptor, [])

    assert interceptor._ledger.get("snap-1") == ()
    assert not (tmp_path / "snapshot_effects.json").exists()
