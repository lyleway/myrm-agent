"""Tests for how SnapshotInterceptor reads the action payload.

Covers: external effects reported by the harness (recorded on the task airbag independently of the
per-turn snapshot dedup) and the privacy ladder's check of the target path the payload names.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.code_execution.interceptor import ActionPayload

from app.services.checkpoint.snapshot_service import SnapshotInterceptor

# ---------------------------------------------------------------------------
# 1. External effects reported by the harness
# ---------------------------------------------------------------------------


def _effect_payload(*, effects: list[str], session_id: str = "sess-1") -> ActionPayload:
    return {"session_id": session_id, "command": "cmd", "external_effects": effects}


@pytest.mark.asyncio
async def test_effect_only_command_is_recorded_and_gets_the_turn_snapshot(interceptor: SnapshotInterceptor) -> None:
    """No action is judged by what it does: the first one of a turn takes the turn's snapshot, whatever it reaches."""
    airbag = MagicMock()
    with (
        patch("app.services.checkpoint.snapshot_service.get_task_airbag_service", return_value=airbag),
        patch.object(interceptor, "_safe_snapshot_with_lock", new_callable=AsyncMock) as mock_snapshot,
    ):
        await interceptor.before_action("/tmp/ws", "bash", _effect_payload(effects=["container_cloud"]))

    airbag.record_session_external_effects.assert_called_once_with("sess-1", ["container_cloud"])
    mock_snapshot.assert_awaited_once()
    # The restore point is stored before the actions of its turn run, so what they reach is not part of its metadata.
    assert mock_snapshot.call_args.args[-1] == {"agent_id": "unknown_agent"}


@pytest.mark.asyncio
async def test_effects_are_recorded_after_the_turn_was_already_snapshotted(interceptor: SnapshotInterceptor) -> None:
    """Per-turn dedup guards snapshots only; a later external effect in the same turn must still be recorded."""
    airbag = MagicMock()
    with (
        patch("app.services.checkpoint.snapshot_service.get_task_airbag_service", return_value=airbag),
        patch.object(interceptor, "_safe_snapshot_with_lock", new_callable=AsyncMock),
    ):
        interceptor._mark_turn_snapshotted(("/tmp/ws", "unknown_turn"))
        await interceptor.before_action("/tmp/ws", "bash", _effect_payload(effects=["database"]))

    airbag.record_session_external_effects.assert_called_once_with("sess-1", ["database"])


@pytest.mark.asyncio
async def test_payload_without_effects_never_touches_the_airbag(interceptor: SnapshotInterceptor) -> None:
    payload: ActionPayload = {"session_id": "sess-1", "command": "rm -rf /tmp/test"}
    airbag = MagicMock()
    with (
        patch("app.services.checkpoint.snapshot_service.get_task_airbag_service", return_value=airbag),
        patch.object(interceptor, "_safe_snapshot_with_lock", new_callable=AsyncMock) as mock_snapshot,
    ):
        await interceptor.before_action("/tmp/ws", "bash", payload)

    airbag.record_session_external_effects.assert_not_called()
    mock_snapshot.assert_awaited_once()


# ---------------------------------------------------------------------------
# 2. Privacy ladder checks the target the payload names
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target",
    ["/elsewhere/file.txt", "/etc/passwd", "/dev/sda"],
    ids=["outside_workspace", "system_path", "device"],
)
async def test_a_target_the_ladder_forbids_is_neither_snapshotted_nor_stopped(
    interceptor: SnapshotInterceptor, target: str
) -> None:
    """The hook never stops an action (the harness swallows what it raises), so a refused target only gets no restore point."""
    payload: ActionPayload = {"session_id": "sess-1", "path": target}
    with patch.object(interceptor, "_safe_snapshot_with_lock", new_callable=AsyncMock) as mock_snapshot:
        await interceptor.before_action("/tmp/ws", "file_write", payload)

    mock_snapshot.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_target_inside_the_workspace_is_snapshotted(interceptor: SnapshotInterceptor) -> None:
    payload: ActionPayload = {"session_id": "sess-1", "path": "/tmp/ws/src/file.txt"}
    with patch.object(interceptor, "_safe_snapshot_with_lock", new_callable=AsyncMock) as mock_snapshot:
        await interceptor.before_action("/tmp/ws", "file_write", payload)

    mock_snapshot.assert_awaited_once()
