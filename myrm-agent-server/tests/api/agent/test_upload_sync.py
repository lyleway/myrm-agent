"""Tests for app.services.agent.params.enrichment.upload_sync.

Verifies uploaded file workspace sync and query injection logic.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.params.enrichment.upload_sync import (
    _MAX_SYNC_TOTAL_BYTES,
    _SYNC_THRESHOLD_BYTES,
    _sanitize_filename,
    inject_uploaded_files_into_query,
    sync_uploaded_files_to_workspace,
)


class TestSyncUploadedFilesToWorkspace:
    """Tests for sync_uploaded_files_to_workspace."""

    @pytest.mark.asyncio
    async def test_skips_small_files(self, tmp_path: Path):
        """Files under threshold should not be copied."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        small_file = File(
            id="file_small",
            purpose=FilePurpose.UPLOAD,
            filename="tiny.csv",
            content_type="text/csv",
            size=1024,
            storage_path="uploads/file_small/tiny.csv",
        )

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(return_value=small_file)
        with patch("app.core.storage.files_service", mock_svc):
            workspace = str(tmp_path)
            result = await sync_uploaded_files_to_workspace(["file_small"], workspace)

        assert result == []
        assert not os.path.exists(os.path.join(workspace, "_uploaded"))

    @pytest.mark.asyncio
    async def test_copies_a_small_file_the_caller_names_as_always_synced(self, tmp_path: Path):
        """A stored file an @ reference could not inline is synced whatever its size: its path is the only way left to read it."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        content = b"a,b\n1,2\n"
        small_file = File(
            id="file_small",
            purpose=FilePurpose.UPLOAD,
            filename="tiny.csv",
            content_type="text/csv",
            size=len(content),
            storage_path="uploads/file_small/tiny.csv",
        )

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(return_value=small_file)
        mock_svc.get_file_content_by_path = AsyncMock(return_value=content)
        with patch("app.core.storage.files_service", mock_svc):
            workspace = str(tmp_path)
            skipped = await sync_uploaded_files_to_workspace(["file_small"], workspace, always_sync_ids={"file_other"})
            result = await sync_uploaded_files_to_workspace(["file_small"], workspace, always_sync_ids={"file_small"})

        assert skipped == []
        assert result == [("tiny.csv", "_uploaded/tiny.csv")]
        assert len(content) <= _SYNC_THRESHOLD_BYTES
        assert Path(workspace, "_uploaded", "tiny.csv").read_bytes() == content

    @pytest.mark.asyncio
    async def test_copies_a_small_image_so_the_model_can_reference_it(self, tmp_path: Path):
        """An attached image is synced whatever its size: its path is the only handle the model can pass to a tool."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        content = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        small_image = File(
            id="file_img",
            purpose=FilePurpose.UPLOAD,
            filename="photo.png",
            content_type="image/png",
            size=len(content),
            storage_path="uploads/file_img/photo.png",
        )

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(return_value=small_image)
        mock_svc.get_file_content_by_path = AsyncMock(return_value=content)
        with patch("app.core.storage.files_service", mock_svc):
            workspace = str(tmp_path)
            result = await sync_uploaded_files_to_workspace(["file_img"], workspace)

        assert result == [("photo.png", "_uploaded/photo.png")]
        assert len(content) <= _SYNC_THRESHOLD_BYTES
        assert Path(workspace, "_uploaded", "photo.png").read_bytes() == content

    @pytest.mark.asyncio
    async def test_copies_large_file(self, tmp_path: Path):
        """Files exceeding threshold should be copied to _uploaded/."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        content = b"x" * (_SYNC_THRESHOLD_BYTES + 1)
        large_file = File(
            id="file_big",
            purpose=FilePurpose.UPLOAD,
            filename="big_data.csv",
            content_type="text/csv",
            size=len(content),
            storage_path="uploads/file_big/big_data.csv",
        )

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(return_value=large_file)
        mock_svc.get_file_content_by_path = AsyncMock(return_value=content)
        with patch("app.core.storage.files_service", mock_svc):
            workspace = str(tmp_path)
            result = await sync_uploaded_files_to_workspace(["file_big"], workspace)

        assert len(result) == 1
        filename, rel_path = result[0]
        assert filename == "big_data.csv"
        assert rel_path == "_uploaded/big_data.csv"
        dest = os.path.join(workspace, rel_path)
        assert os.path.isfile(dest)
        with open(dest, "rb") as f:
            assert f.read() == content

    @pytest.mark.asyncio
    async def test_skips_missing_file(self, tmp_path: Path):
        """Missing file IDs should be silently skipped."""
        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(return_value=None)
        with patch("app.core.storage.files_service", mock_svc):
            workspace = str(tmp_path)
            result = await sync_uploaded_files_to_workspace(["file_ghost"], workspace)

        assert result == []

    @pytest.mark.asyncio
    async def test_skips_a_file_whose_content_cannot_be_read(self, tmp_path: Path):
        """A file the storage cannot read is left out; the readable upload of the same message still syncs."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        content = b"x" * (_SYNC_THRESHOLD_BYTES + 1)
        files = {
            file_id: File(
                id=file_id,
                purpose=FilePurpose.UPLOAD,
                filename=f"{file_id}.csv",
                content_type="text/csv",
                size=len(content),
                storage_path=f"uploads/{file_id}/{file_id}.csv",
            )
            for file_id in ("file_lost", "file_ok")
        }

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(side_effect=files.get)
        mock_svc.get_file_content_by_path = AsyncMock(side_effect=[None, content])
        with patch("app.core.storage.files_service", mock_svc):
            result = await sync_uploaded_files_to_workspace(["file_lost", "file_ok"], str(tmp_path))

        assert result == [("file_ok.csv", "_uploaded/file_ok.csv")]
        assert not Path(tmp_path, "_uploaded", "file_lost.csv").exists()

    @pytest.mark.asyncio
    async def test_a_file_that_fails_to_sync_costs_only_itself(self, tmp_path: Path):
        """A storage error on one upload is logged and the next upload of the message still syncs."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        content = b"x" * (_SYNC_THRESHOLD_BYTES + 1)
        healthy = File(
            id="file_ok",
            purpose=FilePurpose.UPLOAD,
            filename="file_ok.csv",
            content_type="text/csv",
            size=len(content),
            storage_path="uploads/file_ok/file_ok.csv",
        )

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(side_effect=[OSError("storage offline"), healthy])
        mock_svc.get_file_content_by_path = AsyncMock(return_value=content)
        with patch("app.core.storage.files_service", mock_svc):
            result = await sync_uploaded_files_to_workspace(["file_broken", "file_ok"], str(tmp_path))

        assert result == [("file_ok.csv", "_uploaded/file_ok.csv")]

    @pytest.mark.asyncio
    async def test_deduplicates_filenames(self, tmp_path: Path):
        """Duplicate filenames across turns should not overwrite each other."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        content = b"y" * (_SYNC_THRESHOLD_BYTES + 1)
        file_meta = File(
            id="file_dup",
            purpose=FilePurpose.UPLOAD,
            filename="report.csv",
            content_type="text/csv",
            size=len(content),
            storage_path="uploads/file_dup/report.csv",
        )

        workspace = str(tmp_path)
        uploaded_dir = os.path.join(workspace, "_uploaded")
        os.makedirs(uploaded_dir)
        with open(os.path.join(uploaded_dir, "report.csv"), "w") as f:
            f.write("old data")

        mock_svc = AsyncMock()
        mock_svc.get_file = AsyncMock(return_value=file_meta)
        mock_svc.get_file_content_by_path = AsyncMock(return_value=content)
        with patch("app.core.storage.files_service", mock_svc):
            result = await sync_uploaded_files_to_workspace(["file_dup"], workspace)

        assert len(result) == 1
        _, rel_path = result[0]
        assert rel_path == "_uploaded/report_1.csv"
        assert os.path.isfile(os.path.join(workspace, "_uploaded", "report.csv"))
        assert os.path.isfile(os.path.join(workspace, rel_path))

    @pytest.mark.asyncio
    async def test_respects_budget_limit(self, tmp_path: Path):
        """Files that would exceed the per-call sync budget should be skipped."""
        from app.core.storage.models import File
        from app.core.storage.types import FilePurpose

        file_size = _MAX_SYNC_TOTAL_BYTES - 1024
        content_fit = b"a" * file_size
        file_fit = File(
            id="file_fit",
            purpose=FilePurpose.UPLOAD,
            filename="fit.bin",
            content_type="application/octet-stream",
            size=file_size,
            storage_path="uploads/file_fit/fit.bin",
        )

        content_over = b"b" * (_SYNC_THRESHOLD_BYTES + 1)
        file_over = File(
            id="file_over",
            purpose=FilePurpose.UPLOAD,
            filename="over.bin",
            content_type="application/octet-stream",
            size=len(content_over),
            storage_path="uploads/file_over/over.bin",
        )

        call_count = 0

        async def mock_get_file(fid: str) -> File | None:
            return {"file_fit": file_fit, "file_over": file_over}.get(fid)

        async def mock_get_content(path: str) -> bytes | None:
            nonlocal call_count
            call_count += 1
            return {"uploads/file_fit/fit.bin": content_fit}.get(path)

        mock_svc = AsyncMock()
        mock_svc.get_file = mock_get_file
        mock_svc.get_file_content_by_path = mock_get_content
        workspace = str(tmp_path)
        with patch("app.core.storage.files_service", mock_svc):
            result = await sync_uploaded_files_to_workspace(["file_fit", "file_over"], workspace)

        assert len(result) == 1
        assert result[0][0] == "fit.bin"
        assert call_count == 1


class TestInjectUploadedFilesIntoQuery:
    """Tests for inject_uploaded_files_into_query."""

    def test_string_query(self):
        synced = [("data.csv", "_uploaded/data.csv")]
        result = inject_uploaded_files_into_query("Analyze this", synced)
        assert isinstance(result, str)
        assert "<uploaded_files_in_workspace>" in result
        assert 'workspace_path="_uploaded/data.csv"' in result

    def test_empty_synced_noop(self):
        result = inject_uploaded_files_into_query("Hello", [])
        assert result == "Hello"

    def test_multimodal_query(self):
        query = [
            {"type": "text", "text": "Check the data"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,xxx"}},
        ]
        synced = [("report.xlsx", "_uploaded/report.xlsx")]
        result = inject_uploaded_files_into_query(query, synced)
        assert isinstance(result, list)
        assert "<uploaded_files_in_workspace>" in result[0]["text"]


class TestSanitizeFilename:
    def test_strips_path_separators(self):
        assert _sanitize_filename("../../etc/passwd") == "passwd"

    def test_strips_null_bytes(self):
        assert _sanitize_filename("file\0name.csv") == "filename.csv"

    def test_empty_becomes_unnamed(self):
        assert _sanitize_filename("") == "unnamed_file"

    def test_normal_filename_unchanged(self):
        assert _sanitize_filename("my_data.csv") == "my_data.csv"
