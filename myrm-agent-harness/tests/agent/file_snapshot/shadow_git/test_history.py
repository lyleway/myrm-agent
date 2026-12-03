"""A project's chain of shadow git snapshots: listing it and deleting its newest link.

Covers: the order and limit of the list, what the list reads back from the commit message, a commit whose date git
reports oddly, and the rule that only the newest snapshot can be deleted so the chain stays whole.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger


async def _chain(store: ShadowGitSnapshotStore, workspace: Path, length: int) -> list[str]:
    """``length`` snapshots of ``workspace``, oldest first, each taken after a change."""
    ids = []
    for step in range(length):
        (workspace / "hello.py").write_text(f"v{step}\n")
        ids.append(await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, f"step-{step}"))
    return ids


async def test_the_list_is_newest_first(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    older, newer = await _chain(store, workspace, 2)

    assert [s.snapshot_id for s in await store.list_snapshots(str(workspace))] == [newer, older]


async def test_the_list_stops_at_the_limit(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await _chain(store, workspace, 5)

    assert len(await store.list_snapshots(str(workspace), limit=3)) == 3


async def test_a_workspace_without_snapshots_lists_none(store: ShadowGitSnapshotStore, tmp_path: Path) -> None:
    empty = tmp_path / "empty_ws"
    empty.mkdir()

    assert await store.list_snapshots(str(empty)) == []


async def test_the_list_reads_back_what_was_recorded_with_a_snapshot(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    await store.take_snapshot(
        str(workspace),
        SnapshotTrigger.EXECUTE_TERMINAL,
        "ran a command",
        metadata={"external_effects": ("database",), "agent_id": "agent-x"},
    )

    (info,) = await store.list_snapshots(str(workspace))

    assert info.trigger is SnapshotTrigger.EXECUTE_TERMINAL
    assert info.description == "ran a command"
    assert info.file_count == 2
    assert info.working_dir == str(workspace)
    assert info.metadata == {"external_effects": ["database"], "agent_id": "agent-x"}


async def test_an_empty_description_lists_as_empty(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.EXECUTE_TERMINAL, "")

    assert (await store.list_snapshots(str(workspace)))[0].description == ""


async def test_a_creation_time_git_reports_oddly_lists_as_zero(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "x")

    async def odd_log(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        if args[:2] == ("git", "log"):
            return f"{'a' * 40}\nnot-a-number\nsnapshot manual: test\n\n---END---"
        return ""

    monkeypatch.setattr(store, "_run_cmd", odd_log)
    (info,) = await store.list_snapshots(str(workspace))

    assert info.created_at == 0.0


async def test_deleting_the_newest_snapshot_makes_its_parent_the_newest(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    older, newest = await _chain(store, workspace, 2)

    assert await store.delete_snapshot(newest) is True

    assert [s.snapshot_id for s in await store.list_snapshots(str(workspace))] == [older]


async def test_deleting_the_only_snapshot_empties_the_chain(store: ShadowGitSnapshotStore, workspace: Path) -> None:
    (only,) = await _chain(store, workspace, 1)

    assert await store.delete_snapshot(only) is True

    assert await store.list_snapshots(str(workspace)) == []


async def test_a_snapshot_in_the_middle_of_the_chain_cannot_be_deleted(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    oldest, _newest = await _chain(store, workspace, 2)

    assert await store.delete_snapshot(oldest) is False
    assert len(await store.list_snapshots(str(workspace))) == 2


@pytest.mark.parametrize("snapshot_id", ["not-a-hash", "deadbeef" * 5], ids=["no commit id", "unknown commit"])
async def test_deleting_something_that_is_no_snapshot_is_refused(
    store: ShadowGitSnapshotStore, workspace: Path, snapshot_id: str
) -> None:
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "x")

    assert await store.delete_snapshot(snapshot_id) is False


async def test_a_delete_of_a_snapshot_that_is_no_longer_the_newest_is_refused(
    store: ShadowGitSnapshotStore, workspace: Path
) -> None:
    """The caller read the list, then another turn took a snapshot: the delete must not roll that one back."""
    (stale,) = await _chain(store, workspace, 1)
    (workspace / "hello.py").write_text("v2\n")
    await store.take_snapshot(str(workspace), SnapshotTrigger.MANUAL, "second")

    assert await store.delete_snapshot(stale) is False
    assert len(await store.list_snapshots(str(workspace))) == 2


async def test_a_delete_is_refused_when_git_cannot_find_the_ref(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (snapshot_id,) = await _chain(store, workspace, 1)
    real_run = store._run_cmd

    async def fail_rev_parse(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        if args[:2] == ("git", "rev-parse") and "--verify" in args:
            raise RuntimeError("rev-parse failed")
        return await real_run(*args, env=env, stdin_data=stdin_data)

    monkeypatch.setattr(store, "_run_cmd", fail_rev_parse)

    assert await store.delete_snapshot(snapshot_id) is False


async def test_a_delete_is_refused_when_the_ref_cannot_be_moved(
    store: ShadowGitSnapshotStore, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _older, newest = await _chain(store, workspace, 2)
    real_run = store._run_cmd

    async def fail_update_ref(*args: str, env: dict[str, str] | None = None, stdin_data: bytes | None = None) -> str:
        if "update-ref" in args:
            raise RuntimeError("update-ref failed")
        return await real_run(*args, env=env, stdin_data=stdin_data)

    monkeypatch.setattr(store, "_run_cmd", fail_update_ref)

    assert await store.delete_snapshot(newest) is False
