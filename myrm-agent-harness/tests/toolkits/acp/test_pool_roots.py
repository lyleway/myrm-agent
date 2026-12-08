"""RuntimePool roots passthrough: only a backend that declares it takes roots gets the folders that exist."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.status_updates import ROOTS_NOT_ATTACHED_STATUS
from myrm_agent_harness.toolkits.acp.types import (
    BackendCapabilities,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
)
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("tmp", "ws")


def _pool_with_backend(supports_roots: bool, captured: list[Sequence[str] | None]) -> RuntimePool:
    pool = RuntimePool(max_concurrent=1)
    pool.register("claude", RuntimeConfig(backend_type="cli", command="claude"))
    backend = MagicMock()
    backend.capabilities = BackendCapabilities(supports_roots=supports_roots)
    backend.close = AsyncMock()

    async def fake_run_turn(
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: object | None = None,
        history: object | None = None,
    ):
        captured.append(roots)
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

    backend.run_turn = fake_run_turn
    pool.get = MagicMock(return_value=backend)
    pool._new_backend = MagicMock(return_value=backend)  # type: ignore[method-assign]
    return pool


async def _events(
    pool: RuntimePool, *, roots: Sequence[str] | None, workspace: str = _WORKSPACE, mode: str = "persistent"
) -> list[RuntimeEvent]:
    return [
        event
        async for event in pool.run_turn("claude", "work", session_id="s1", roots=roots, workspace=workspace, mode=mode)
    ]


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path]:
    first, second = tmp_path / "first", tmp_path / "second dir"
    first.mkdir()
    second.mkdir()
    return first, second


@pytest.mark.asyncio
async def test_a_backend_that_takes_roots_gets_the_folders_of_the_turn_in_the_order_given(
    folders: tuple[Path, Path],
) -> None:
    first, second = folders
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(True, captured)

    events = await _events(pool, roots=[str(second), str(first)])

    assert captured == [(str(second), str(first))]
    assert [event.type for event in events] == [RuntimeEventType.DONE]


@pytest.mark.asyncio
async def test_a_oneshot_turn_gets_the_folders_too(folders: tuple[Path, Path]) -> None:
    first, _ = folders
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(True, captured)

    await _events(pool, roots=[str(first)], mode="oneshot")

    assert captured == [(str(first),)]


@pytest.mark.asyncio
async def test_the_workspace_and_a_folder_named_twice_are_handed_over_once(
    folders: tuple[Path, Path], tmp_path: Path
) -> None:
    first, second = folders
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(True, captured)

    await _events(pool, roots=[f"{first}/", str(second), f"{first}/.", str(tmp_path)], workspace=str(tmp_path))

    assert captured == [(str(first), str(second))]


@pytest.mark.asyncio
async def test_a_folder_that_is_gone_or_is_a_file_is_left_out_with_a_warning(
    folders: tuple[Path, Path], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first, _ = folders
    a_file = tmp_path / "notes.txt"
    a_file.write_text("not a folder")
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(True, captured)

    with caplog.at_level("WARNING", logger="myrm_agent_harness.toolkits.acp.runtime.pool"):
        events = await _events(pool, roots=[str(tmp_path / "gone"), str(first), str(a_file)])

    assert captured == [(str(first),)]
    assert [event.type for event in events] == [RuntimeEventType.DONE]
    assert any("pool_roots_missing" in r.message and "dropped=2 of=3" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_a_turn_whose_folders_are_all_gone_passes_none_and_does_not_say_the_backend_cannot_take_them(
    tmp_path: Path,
) -> None:
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(True, captured)

    events = await _events(pool, roots=[str(tmp_path / "gone")])

    assert captured == [None]
    assert [event.type for event in events] == [RuntimeEventType.DONE]


@pytest.mark.asyncio
async def test_a_backend_that_does_not_take_roots_is_told_nothing_and_the_turn_opens_with_a_notice(
    folders: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(False, captured)

    with caplog.at_level("INFO", logger="myrm_agent_harness.toolkits.acp.runtime.pool"):
        events = await _events(pool, roots=[str(path) for path in folders])

    assert captured == [None]
    assert [event.type for event in events] == [RuntimeEventType.STATUS_UPDATE, RuntimeEventType.DONE]
    assert events[0].data == {"status": ROOTS_NOT_ATTACHED_STATUS, "roots": 2}
    assert events[0].session_id == "s1"
    assert any("pool_roots_skipped" in r.message and "roots=2" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_a_turn_without_roots_passes_none_and_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(False, captured)

    with caplog.at_level("INFO", logger="myrm_agent_harness.toolkits.acp.runtime.pool"):
        without = await _events(pool, roots=None)
        empty = await _events(pool, roots=[])

    assert captured == [None, None]
    assert [event.type for event in without + empty] == [RuntimeEventType.DONE, RuntimeEventType.DONE]
    assert not any("pool_roots" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_a_relative_folder_is_refused_before_any_backend_is_touched(folders: tuple[Path, Path]) -> None:
    captured: list[Sequence[str] | None] = []
    pool = _pool_with_backend(True, captured)

    with pytest.raises(ValueError, match="absolute path"):
        await _events(pool, roots=[str(folders[0]), "relative/dir"])

    assert captured == []
    pool.get.assert_not_called()  # type: ignore[attr-defined]
