"""Tests for how upload_sync places a copy in the workspace and what it reports when a file gets none.

The copy is written off the event loop, a file the workspace already holds with the same bytes keeps its path, and a
name that another file holds is never overwritten. A file that had to be copied and was not is named to the caller with
the reason, and a file that needed no copy never is.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.core.storage.models import File
from app.core.storage.types import FilePurpose
from app.services.agent.params.enrichment import upload_sync
from app.services.agent.params.enrichment.upload_sync import (
    _holds,
    _store_copy,
    sync_uploaded_files_to_workspace,
)


def _stored(file_id: str, filename: str, content: bytes, content_type: str = "text/csv") -> tuple[File, bytes]:
    meta = File(
        id=file_id,
        purpose=FilePurpose.UPLOAD,
        filename=filename,
        content_type=content_type,
        size=len(content),
        storage_path=f"uploads/{file_id}/{filename}",
    )
    return meta, content


def _service(*stored: tuple[File, bytes]) -> AsyncMock:
    """A storage double that serves the given files by id and by storage path."""
    by_id = {meta.id: meta for meta, _ in stored}
    by_path = {meta.storage_path: content for meta, content in stored}
    service = AsyncMock()
    service.get_file = AsyncMock(side_effect=by_id.get)
    service.get_file_content_by_path = AsyncMock(side_effect=by_path.get)
    return service


def _uploaded_names(workspace: Path) -> list[str]:
    return sorted(path.name for path in (workspace / "_uploaded").iterdir())


@pytest.mark.asyncio
class TestCopyReuse:
    async def test_a_file_referenced_again_keeps_the_path_it_has(self, tmp_path: Path):
        content = b"a,b\n1,2\n"
        service = _service(_stored("file_1", "report.csv", content))
        with patch("app.core.storage.files_service", service):
            first = await sync_uploaded_files_to_workspace(["file_1"], str(tmp_path), always_sync_ids={"file_1"})
            second = await sync_uploaded_files_to_workspace(["file_1"], str(tmp_path), always_sync_ids={"file_1"})

        assert first == second == [("report.csv", "_uploaded/report.csv")]
        assert _uploaded_names(tmp_path) == ["report.csv"]

    async def test_a_copy_the_agent_changed_is_kept_and_the_original_gets_a_new_name(self, tmp_path: Path):
        original = b"original\n"
        service = _service(_stored("file_1", "report.csv", original))
        with patch("app.core.storage.files_service", service):
            await sync_uploaded_files_to_workspace(["file_1"], str(tmp_path), always_sync_ids={"file_1"})
            (tmp_path / "_uploaded" / "report.csv").write_bytes(b"edited by the agent\n")
            again = await sync_uploaded_files_to_workspace(["file_1"], str(tmp_path), always_sync_ids={"file_1"})

        assert again == [("report.csv", "_uploaded/report_1.csv")]
        assert (tmp_path / "_uploaded" / "report.csv").read_bytes() == b"edited by the agent\n"
        assert (tmp_path / "_uploaded" / "report_1.csv").read_bytes() == original

    async def test_two_different_files_with_one_name_each_keep_their_own_copy(self, tmp_path: Path):
        first_file, second_file = b"first\n", b"second"
        service = _service(_stored("file_a", "r.csv", first_file), _stored("file_b", "r.csv", second_file))
        always = {"file_a", "file_b"}
        with patch("app.core.storage.files_service", service):
            paths = [
                (await sync_uploaded_files_to_workspace([file_id], str(tmp_path), always_sync_ids=always))[0][1]
                for file_id in ("file_a", "file_b", "file_a", "file_b")
            ]

        assert paths == ["_uploaded/r.csv", "_uploaded/r_1.csv", "_uploaded/r.csv", "_uploaded/r_1.csv"]
        assert _uploaded_names(tmp_path) == ["r.csv", "r_1.csv"]

    async def test_a_reused_copy_does_not_use_up_the_budget(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(upload_sync, "_MAX_SYNC_TOTAL_BYTES", 160)
        same_bytes, other_bytes = b"a" * 60, b"c" * 100
        service = _service(
            _stored("file_a", "x.txt", same_bytes),
            _stored("file_a2", "x.txt", same_bytes),
            _stored("file_c", "c.txt", other_bytes),
        )
        always = {"file_a", "file_a2", "file_c"}
        with patch("app.core.storage.files_service", service):
            result = await sync_uploaded_files_to_workspace(
                ["file_a", "file_a2", "file_c"], str(tmp_path), always_sync_ids=always
            )

        assert result == [("x.txt", "_uploaded/x.txt"), ("x.txt", "_uploaded/x.txt"), ("c.txt", "_uploaded/c.txt")]


@pytest.mark.asyncio
async def test_the_copy_is_written_off_the_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    writers: list[int] = []
    real_store_copy = upload_sync._store_copy

    def spy(uploaded_dir: str, safe_name: str, content: bytes) -> tuple[str, bool]:
        writers.append(threading.get_ident())
        return real_store_copy(uploaded_dir, safe_name, content)

    monkeypatch.setattr(upload_sync, "_store_copy", spy)
    service = _service(_stored("file_1", "big.csv", b"x" * 2048))
    with patch("app.core.storage.files_service", service):
        await sync_uploaded_files_to_workspace(["file_1"], str(tmp_path), always_sync_ids={"file_1"})

    assert writers
    assert writers[0] != threading.get_ident()


@pytest.mark.asyncio
class TestNotCopiedReport:
    """What the caller learns about a file that had to be copied and was not."""

    async def test_a_file_the_byte_budget_has_no_room_for_is_named_with_that_reason(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(upload_sync, "_MAX_SYNC_TOTAL_BYTES", 100)
        service = _service(_stored("file_a", "a.csv", b"a" * 60), _stored("file_b", "b.csv", b"b" * 60))
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(
                ["file_a", "file_b"], str(tmp_path), always_sync_ids={"file_a", "file_b"}, not_copied=not_copied
            )

        assert synced == [("a.csv", "_uploaded/a.csv")]
        assert not_copied == [("b.csv", "over_sync_budget")]

    async def test_a_file_whose_content_cannot_be_read_is_named_as_a_failed_copy(self, tmp_path: Path):
        service = _service(_stored("file_a", "a.csv", b"a"))
        service.get_file_content_by_path = AsyncMock(return_value=None)
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(
                ["file_a"], str(tmp_path), always_sync_ids={"file_a"}, not_copied=not_copied
            )

        assert synced == []
        assert not_copied == [("a.csv", "copy_failed")]

    async def test_a_file_that_cannot_be_written_is_named_and_costs_no_other_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        real_store_copy = upload_sync._store_copy

        def refuse_the_first(uploaded_dir: str, safe_name: str, content: bytes) -> tuple[str, bool]:
            if safe_name == "a.csv":
                raise OSError("disk full")
            return real_store_copy(uploaded_dir, safe_name, content)

        monkeypatch.setattr(upload_sync, "_store_copy", refuse_the_first)
        service = _service(_stored("file_a", "a.csv", b"a"), _stored("file_b", "b.csv", b"b"))
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(
                ["file_a", "file_b"], str(tmp_path), always_sync_ids={"file_a", "file_b"}, not_copied=not_copied
            )

        assert synced == [("b.csv", "_uploaded/b.csv")]
        assert not_copied == [("a.csv", "copy_failed")]

    async def test_an_image_whose_copy_failed_is_named_although_nothing_named_it_for_a_copy(self, tmp_path: Path):
        service = _service(_stored("file_i", "photo.png", b"png", content_type="image/png"))
        service.get_file_content_by_path = AsyncMock(return_value=None)
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            await sync_uploaded_files_to_workspace(["file_i"], str(tmp_path), not_copied=not_copied)

        assert not_copied == [("photo.png", "copy_failed")]

    async def test_a_file_that_needs_no_copy_is_never_named(self, tmp_path: Path):
        service = _service(_stored("file_s", "small.csv", b"small"))
        service.get_file_content_by_path = AsyncMock(return_value=None)
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(["file_s"], str(tmp_path), not_copied=not_copied)

        assert synced == []
        assert not_copied == []
        service.get_file_content_by_path.assert_not_called()

    async def test_a_named_file_the_storage_no_longer_has_is_reported_by_its_id(self, tmp_path: Path):
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", _service()):
            synced = await sync_uploaded_files_to_workspace(
                ["file_gone"], str(tmp_path), always_sync_ids={"file_gone"}, not_copied=not_copied
            )

        assert synced == []
        assert not_copied == [("file_gone", "not_found")]

    async def test_a_named_file_the_storage_cannot_describe_is_reported_by_its_id_as_a_failed_copy(self, tmp_path: Path):
        service = _service()
        service.get_file = AsyncMock(side_effect=OSError("storage down"))
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(
                ["file_gone"], str(tmp_path), always_sync_ids={"file_gone"}, not_copied=not_copied
            )

        assert synced == []
        assert not_copied == [("file_gone", "copy_failed")]

    @pytest.mark.parametrize("failure", [None, OSError("storage down")])
    async def test_an_attachment_the_storage_cannot_describe_is_not_reported(self, tmp_path: Path, failure: OSError | None):
        service = _service()
        if failure is not None:
            service.get_file = AsyncMock(side_effect=failure)
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(["file_gone"], str(tmp_path), not_copied=not_copied)

        assert synced == []
        assert not_copied == []

    async def test_ids_past_the_file_limit_are_counted_and_not_looked_up(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(upload_sync, "_MAX_SYNC_FILES", 2)
        stored = [_stored(f"file_{index}", f"f{index}.csv", b"x") for index in range(5)]
        service = _service(*stored)
        ids = [meta.id for meta, _ in stored]
        not_copied: list[tuple[str, str]] = []
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(ids, str(tmp_path), always_sync_ids=set(ids), not_copied=not_copied)

        assert [name for name, _ in synced] == ["f0.csv", "f1.csv"]
        assert not_copied == [("3 more files", "over_file_limit")]
        assert service.get_file.await_count == 2

    async def test_the_report_is_optional(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(upload_sync, "_MAX_SYNC_TOTAL_BYTES", 1)
        service = _service(_stored("file_a", "a.csv", b"aa"))
        with patch("app.core.storage.files_service", service):
            synced = await sync_uploaded_files_to_workspace(["file_a"], str(tmp_path), always_sync_ids={"file_a"})

        assert synced == []


class TestStoreCopy:
    def test_writes_under_the_given_name(self, tmp_path: Path):
        assert _store_copy(str(tmp_path / "_uploaded"), "data.csv", b"1,2") == ("data.csv", True)
        assert (tmp_path / "_uploaded" / "data.csv").read_bytes() == b"1,2"

    def test_a_name_another_file_holds_moves_on_to_the_next_suffix(self, tmp_path: Path):
        uploaded = tmp_path / "_uploaded"
        uploaded.mkdir()
        (uploaded / "data.tar.gz").write_bytes(b"other")
        (uploaded / "data.tar_1.gz").write_bytes(b"another")

        assert _store_copy(str(uploaded), "data.tar.gz", b"mine") == ("data.tar_2.gz", True)
        assert (uploaded / "data.tar.gz").read_bytes() == b"other"

    @pytest.mark.skipif(sys.platform == "win32", reason="creating a symlink needs a privilege on Windows")
    def test_a_symlink_that_holds_the_name_is_not_written_through(self, tmp_path: Path):
        uploaded = tmp_path / "_uploaded"
        uploaded.mkdir()
        outside = tmp_path / "outside.txt"
        (uploaded / "x.txt").symlink_to(outside)

        assert _store_copy(str(uploaded), "x.txt", b"data") == ("x_1.txt", True)
        assert not outside.exists()


class TestHolds:
    def test_identical_bytes(self, tmp_path: Path):
        path = tmp_path / "a.bin"
        path.write_bytes(b"abcdefghij")

        assert _holds(str(path), b"abcdefghij")

    def test_a_different_size(self, tmp_path: Path):
        path = tmp_path / "a.bin"
        path.write_bytes(b"abc")

        assert not _holds(str(path), b"abcd")

    def test_a_difference_in_the_last_chunk(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(upload_sync, "_COMPARE_CHUNK_BYTES", 4)
        path = tmp_path / "a.bin"
        path.write_bytes(b"abcdefghiX")

        assert not _holds(str(path), b"abcdefghij")
        assert _holds(str(path), b"abcdefghiX")

    def test_a_missing_path(self, tmp_path: Path):
        assert not _holds(str(tmp_path / "gone.bin"), b"abc")

    def test_a_directory(self, tmp_path: Path):
        assert not _holds(str(tmp_path), b"abc")
