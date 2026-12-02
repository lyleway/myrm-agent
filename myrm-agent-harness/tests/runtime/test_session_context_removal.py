"""Removing a deleted session's context: its access records and, for an id that is its own key, its directory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.background_worker.registry import (
    get_idle_task_registry,
    reset_idle_task_registry_for_tests,
)
from myrm_agent_harness.runtime.context.cleanup_ops import remove_session_context
from myrm_agent_harness.runtime.context.file_access_tracker import get_file_access_tracker, reset_tracker
from myrm_agent_harness.runtime.paths.execution_paths import PERSISTENT_ROOT_ENV

SESSION = "7f0c1e2a-0000-4000-8000-000000000001"
OTHER_SESSION = "7f0c1e2a-0000-4000-8000-000000000002"


@pytest.fixture
async def context_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Path]:
    """A context root of its own, with the shared access tracker rebuilt inside it."""
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(tmp_path))
    await reset_tracker()
    root = tmp_path / ".context"
    root.mkdir()
    yield root
    await reset_tracker()


def _write_session_context(root: Path, session_id: str) -> Path:
    """What a chat leaves in the context root: offload files and the two GUI manifests."""
    session_dir = root / session_id
    (session_dir / "snapshots").mkdir(parents=True)
    (session_dir / "snapshots" / "1700000000_ab12cd34.jsonl.gz").write_bytes(b"snapshot")
    (session_dir / "branches.json").write_text("[]", encoding="utf-8")
    (session_dir / "pinned_context_files.json").write_text("{}", encoding="utf-8")
    return session_dir


async def _record_access(root: Path, session_id: str) -> None:
    tracker = await get_file_access_tracker()
    await tracker.record_access(str(root / session_id / "snapshots" / "1700000000_ab12cd34.jsonl.gz"), session_id)


async def _tracked_sessions() -> int:
    tracker = await get_file_access_tracker()
    return (await tracker.get_statistics())["total_sessions"]


async def test_removes_the_whole_session_directory_and_leaves_other_sessions_alone(context_root: Path) -> None:
    removed = _write_session_context(context_root, SESSION)
    kept = _write_session_context(context_root, OTHER_SESSION)

    await remove_session_context(SESSION)

    assert not removed.exists(), "branch bookmarks and pins outlive the chat they belong to"
    assert (kept / "branches.json").is_file()
    assert (kept / "snapshots" / "1700000000_ab12cd34.jsonl.gz").is_file()


async def test_removes_the_access_records_of_the_session_only(context_root: Path) -> None:
    _write_session_context(context_root, SESSION)
    _write_session_context(context_root, OTHER_SESSION)
    await _record_access(context_root, SESSION)
    await _record_access(context_root, OTHER_SESSION)

    await remove_session_context(SESSION)

    tracker = await get_file_access_tracker()
    assert await tracker.get_session_files(SESSION) == []
    assert len(await tracker.get_session_files(OTHER_SESSION)) == 1


async def test_removes_the_access_records_of_a_session_whose_directory_is_already_gone(context_root: Path) -> None:
    """A directory emptied by the retention sweep leaves its records behind; deleting the session still drops them."""
    await _record_access(context_root, SESSION)

    await remove_session_context(SESSION)

    assert await _tracked_sessions() == 0


async def test_a_session_that_left_nothing_is_not_an_error(context_root: Path) -> None:
    kept = _write_session_context(context_root, OTHER_SESSION)

    await remove_session_context(SESSION)
    await remove_session_context(SESSION)

    assert (kept / "branches.json").is_file()


async def test_without_a_context_root_nothing_is_created(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Opening the tracker would create the root, so a host that never wrote context must not get one."""
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(tmp_path))
    await reset_tracker()

    await remove_session_context(SESSION)

    assert list(tmp_path.iterdir()) == []
    await reset_tracker()


async def test_an_empty_session_id_removes_nothing(context_root: Path) -> None:
    """An empty id would be addressed as the shared ``default`` directory."""
    shared = _write_session_context(context_root, "default")

    await remove_session_context("")

    assert (shared / "branches.json").is_file()


@pytest.mark.parametrize(
    ("session_id", "directory"),
    [
        ("system", "system"),
        ("System", "system"),
        ("_system", "system"),
        ("system_", "system"),
        ("default", "default"),
        ("_", "default"),
        ("a:b", "a_b"),
        ("x" * 70, "x" * 64),
    ],
)
async def test_an_id_that_does_not_own_its_directory_keeps_it(
    context_root: Path, session_id: str, directory: str
) -> None:
    """Only an id that is its own key owns its directory: ``system`` holds host state, ``default`` serves every id
    without a key, and ``a:b`` or an over-long id reaches the directory of ``a_b`` or of its first 64 characters."""
    shared = context_root / directory
    shared.mkdir()
    (shared / "keep.txt").write_text("keep", encoding="utf-8")

    await remove_session_context(session_id)

    assert (shared / "keep.txt").is_file()


async def test_a_chat_named_system_cannot_take_the_idle_task_registry_with_it(
    context_root: Path, tmp_path: Path
) -> None:
    """The registry keeps its database in ``<root>/.context/system``; with the directory gone every enqueue fails."""
    reset_idle_task_registry_for_tests()
    try:
        registry = get_idle_task_registry(str(tmp_path))
        await registry.enqueue("some-chat", "any_task", {})

        await remove_session_context("system")

        await registry.enqueue("another-chat", "any_task", {})
        assert await registry.has_pending("some-chat")
    finally:
        reset_idle_task_registry_for_tests()


async def test_the_records_of_a_shared_directory_stay_with_it(context_root: Path) -> None:
    """Every id that falls back to ``default`` writes records under that key, so one chat's deletion keeps them."""
    (context_root / "default").mkdir()
    await _record_access(context_root, "default")

    await remove_session_context("default")

    assert await _tracked_sessions() == 1


async def test_an_id_whose_key_differs_loses_its_own_records_and_keeps_the_directory(context_root: Path) -> None:
    """A record is keyed by the exact id, so only ``a:b``'s go; the directory is the one ``a_b`` writes into."""
    (context_root / "a_b").mkdir()
    await _record_access(context_root, "a:b")
    await _record_access(context_root, "a_b")

    await remove_session_context("a:b")

    tracker = await get_file_access_tracker()
    assert await tracker.get_session_files("a:b") == []
    assert len(await tracker.get_session_files("a_b")) == 1
    assert (context_root / "a_b").is_dir()


async def test_a_traversal_id_cannot_reach_outside_the_context_root(context_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")

    await remove_session_context("../outside")

    assert (outside / "keep.txt").is_file()


async def test_a_symlinked_session_directory_is_refused_and_its_target_survives(
    context_root: Path, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    (context_root / SESSION).symlink_to(target, target_is_directory=True)

    with pytest.raises(OSError):
        await remove_session_context(SESSION)

    assert (target / "keep.txt").is_file()
