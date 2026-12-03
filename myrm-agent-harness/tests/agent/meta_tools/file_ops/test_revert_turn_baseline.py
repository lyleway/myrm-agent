"""An undo returns each file to the state before the turn first changed it, however often the turn wrote it.

The snapshots come from the real ``SnapshotObserver`` and the files from real writes, so the revert sees what a turn
of the file tools leaves behind: one snapshot for every write, in the order of the writes.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.observers import snapshot_observer
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import (
    FileSnapshot,
    SnapshotObserver,
    SnapshotOp,
    SnapshotSkipReason,
    SnapshotStore,
    set_current_message_id,
)
from myrm_agent_harness.agent.meta_tools.file_ops.revert_service import RevertService, baseline_snapshots
from myrm_agent_harness.core.context_vars import workspace_root_var

_SESSION = "s1"


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fresh store, the session the tests ask about, and no background persistence (the hydrate tests persist)."""
    SnapshotStore.reset()
    monkeypatch.setattr(snapshot_observer, "_get_session_id", lambda: _SESSION)
    monkeypatch.setattr(SnapshotObserver, "_schedule_persist", staticmethod(lambda *_args: None))
    yield
    SnapshotStore.reset()


@pytest.fixture
def workspace(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "chat_workspace"
    root.mkdir()
    token = workspace_root_var.set(str(root))
    yield root
    workspace_root_var.reset(token)


async def _write(target: Path, text: str, *, typed: str | None = None) -> None:
    """Write ``target`` as the file tools do: the observer is told the old text, or that the file is new."""
    observer = SnapshotObserver()
    typed = typed or str(target)
    if target.exists():
        old = target.read_text(encoding="utf-8")
        target.write_text(text, encoding="utf-8")
        await observer.on_file_modified(typed, old, text)
    else:
        target.write_text(text, encoding="utf-8")
        await observer.on_file_created(typed, text)


class TestOneTurnWritesOneFileManyTimes:
    @pytest.mark.asyncio
    async def test_a_file_created_and_then_edited_is_removed(self, workspace: Path) -> None:
        set_current_message_id("m1")
        notes = workspace / "notes.md"
        await _write(notes, "first draft")
        await _write(notes, "second draft")

        result = await RevertService.revert_message(_SESSION, "m1")

        assert result.reverted_files == [str(notes)]
        assert result.warnings == []
        assert not notes.exists()

    @pytest.mark.asyncio
    async def test_a_file_edited_twice_returns_to_the_text_before_the_turn(self, workspace: Path) -> None:
        set_current_message_id("m1")
        notes = workspace / "notes.md"
        notes.write_text("before the turn", encoding="utf-8")
        await _write(notes, "after the first edit")
        await _write(notes, "after the second edit")

        result = await RevertService.revert_message(_SESSION, "m1")

        assert result.reverted_files == [str(notes)]
        assert notes.read_text(encoding="utf-8") == "before the turn"

    @pytest.mark.asyncio
    async def test_a_file_created_and_edited_twice_is_removed(self, workspace: Path) -> None:
        set_current_message_id("m1")
        notes = workspace / "notes.md"
        for text in ("one", "two", "three"):
            await _write(notes, text)

        await RevertService.revert_message(_SESSION, "m1")

        assert not notes.exists()

    @pytest.mark.asyncio
    async def test_every_file_returns_to_its_own_baseline(self, workspace: Path) -> None:
        set_current_message_id("m1")
        edited_twice, created, edited_once = workspace / "a.md", workspace / "b.md", workspace / "c.md"
        edited_twice.write_text("a0", encoding="utf-8")
        edited_once.write_text("c0", encoding="utf-8")
        await _write(edited_twice, "a1")
        await _write(created, "b1")
        await _write(edited_once, "c1")
        await _write(created, "b2")
        await _write(edited_twice, "a2")

        result = await RevertService.revert_message(_SESSION, "m1")

        assert result.reverted_files == [str(edited_twice), str(created), str(edited_once)]
        assert edited_twice.read_text(encoding="utf-8") == "a0"
        assert not created.exists()
        assert edited_once.read_text(encoding="utf-8") == "c0"

    @pytest.mark.asyncio
    async def test_one_file_typed_three_ways_is_one_file(self, workspace: Path) -> None:
        set_current_message_id("m1")
        notes = workspace / "notes.md"
        await _write(notes, "one", typed="notes.md")
        await _write(notes, "two", typed="/workspace/notes.md")
        await _write(notes, "three", typed=str(notes))

        changes = await RevertService.get_message_changes(_SESSION, "m1")
        result = await RevertService.revert_message(_SESSION, "m1")

        assert [c.path for c in changes] == ["notes.md"]
        assert result.reverted_files == ["notes.md"]
        assert not notes.exists()

    @pytest.mark.asyncio
    async def test_a_baseline_that_was_not_stored_leaves_the_file_as_it_is(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Restoring a later snapshot would report a text the turn never started from as the undone state."""
        monkeypatch.setattr(snapshot_observer, "MAX_FILE_BYTES", 10)
        set_current_message_id("m1")
        big, small = workspace / "big.md", workspace / "small.md"
        big.write_text("x" * 20, encoding="utf-8")
        small.write_text("s0", encoding="utf-8")
        await _write(big, "short")
        await _write(big, "short and edited")
        await _write(small, "s1")

        result = await RevertService.revert_message(_SESSION, "m1")

        assert result.reverted_files == [str(small)]
        assert result.skipped_files == [str(big)]
        assert big.read_text(encoding="utf-8") == "short and edited"
        assert small.read_text(encoding="utf-8") == "s0"

    @pytest.mark.asyncio
    async def test_the_changes_name_each_file_once_with_its_first_operation(self, workspace: Path) -> None:
        set_current_message_id("m1")
        created, edited = workspace / "created.md", workspace / "edited.md"
        edited.write_text("e0", encoding="utf-8")
        await _write(created, "c1")
        await _write(edited, "e1")
        await _write(created, "c2")
        await _write(edited, "e2")

        changes = await RevertService.get_message_changes(_SESSION, "m1")
        by_message = await RevertService.get_session_changes(_SESSION)

        assert [(c.path, c.operation, c.has_original) for c in changes] == [
            (str(created), "create", False),
            (str(edited), "modify", True),
        ]
        assert list(by_message) == ["m1"]
        assert [c.path for c in by_message["m1"]] == [str(created), str(edited)]


class TestSessionRevert:
    @pytest.mark.asyncio
    async def test_a_file_edited_in_two_messages_returns_to_the_text_before_the_session(self, workspace: Path) -> None:
        notes = workspace / "notes.md"
        notes.write_text("before the session", encoding="utf-8")
        set_current_message_id("m1")
        await _write(notes, "after the first message")
        set_current_message_id("m2")
        await _write(notes, "after the second message")

        result = await RevertService.revert_session(_SESSION)

        assert result.reverted_files == [str(notes)]
        assert notes.read_text(encoding="utf-8") == "before the session"

    @pytest.mark.asyncio
    async def test_a_file_created_in_one_message_and_edited_in_the_next_is_removed(self, workspace: Path) -> None:
        notes = workspace / "notes.md"
        set_current_message_id("m1")
        await _write(notes, "created")
        set_current_message_id("m2")
        await _write(notes, "edited")

        await RevertService.revert_session(_SESSION)

        assert not notes.exists()

    @pytest.mark.asyncio
    async def test_the_time_of_a_change_decides_which_message_came_first(self, workspace: Path) -> None:
        """Messages loaded from disk arrive by file name, so the store's order is not the order they ran."""
        notes = workspace / "notes.md"
        notes.write_text("after the second message", encoding="utf-8")
        store = SnapshotStore.get()
        store.record(
            _SESSION, "b-later", FileSnapshot(str(notes), SnapshotOp.MODIFY, "after the first", timestamp=200.0)
        )
        store.record(_SESSION, "a-earlier", FileSnapshot(str(notes), SnapshotOp.MODIFY, "before", timestamp=100.0))
        # The store holds the later message first: the first snapshot by time is in the second message.
        assert list(store.get_session_snapshots(_SESSION)) == ["b-later", "a-earlier"]

        await RevertService.revert_session(_SESSION)

        assert notes.read_text(encoding="utf-8") == "before"

    @pytest.mark.asyncio
    async def test_a_baseline_stored_as_skipped_stays_the_first_after_a_reload(self, workspace: Path) -> None:
        notes = workspace / "notes.md"
        notes.write_text("a text no snapshot holds", encoding="utf-8")
        store = SnapshotStore.get()
        store.record_skipped(
            _SESSION, "m1", str(notes), SnapshotOp.MODIFY, SnapshotSkipReason.FILE_TOO_LARGE, timestamp=100.0
        )
        store.record(
            _SESSION, "m2", FileSnapshot(str(notes), SnapshotOp.MODIFY, "a text of the middle", timestamp=200.0)
        )
        await store.persist_to_disk(str(workspace), _SESSION, "m1")
        await store.persist_to_disk(str(workspace), _SESSION, "m2")
        SnapshotStore.reset()

        reloaded = SnapshotStore.get()
        assert await reloaded.merge_session_from_disk(str(workspace), _SESSION)
        assert [s.timestamp for s in reloaded.get_message_snapshots(_SESSION, "m1")] == [100.0]
        result = await RevertService.revert_session(_SESSION)

        assert result.reverted_files == []
        assert result.skipped_files == [str(notes)]
        assert notes.read_text(encoding="utf-8") == "a text no snapshot holds"

    @pytest.mark.asyncio
    async def test_a_session_without_snapshots_reverts_nothing(self) -> None:
        result = await RevertService.revert_session(_SESSION)

        assert (result.reverted_files, result.warnings, result.skipped_files) == ([], [], [])


class TestBaselineSnapshots:
    def test_the_first_snapshot_of_each_file_in_the_order_the_files_were_first_changed(self, workspace: Path) -> None:
        first_a = FileSnapshot("a.md", SnapshotOp.CREATE, None)
        first_b = FileSnapshot("/workspace/b.md", SnapshotOp.MODIFY, "b0")
        later_a = FileSnapshot(str(workspace / "a.md"), SnapshotOp.MODIFY, "a1")
        later_b = FileSnapshot("b.md", SnapshotOp.MODIFY, "b1")

        assert baseline_snapshots([first_a, first_b, later_a, later_b]) == [first_a, first_b]
