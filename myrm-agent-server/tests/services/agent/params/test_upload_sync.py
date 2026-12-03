"""Tests for upload_sync: the query injection, the filename sanitizer and the production listing of uploads."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.params.conversion.chat_context import ChatContext
from app.services.agent.params.enrichment import enrich_query
from app.services.agent.params.enrichment.upload_sync import (
    _NOT_COPIED_NOTICE,
    _sanitize_filename,
    inject_uploaded_files_into_query,
)
from app.services.agent.params.models import AgentRequest

# Above the 100 KB threshold from which a non-image upload is synced into the workspace.
_LARGE_UPLOAD_BYTES = 200 * 1024


class TestInjectUploadedFilesIntoQuery:
    """Tests for inject_uploaded_files_into_query."""

    def test_empty_synced_files_returns_original(self) -> None:
        query = "Hello world"
        result = inject_uploaded_files_into_query(query, [])
        assert result == "Hello world"

    def test_every_file_is_listed_in_one_block_in_the_given_order(self) -> None:
        synced = [("notes.txt", "_uploaded/notes.txt"), ("manual.pdf", "_uploaded/manual.pdf")]

        result = inject_uploaded_files_into_query("Review these", synced)

        assert result == (
            "Review these\n\n"
            "<uploaded_files_in_workspace>\n"
            '  <file name="notes.txt" workspace_path="_uploaded/notes.txt"/>\n'
            '  <file name="manual.pdf" workspace_path="_uploaded/manual.pdf"/>\n'
            "</uploaded_files_in_workspace>"
        )

    def test_names_with_markup_characters_are_quoted(self) -> None:
        result = inject_uploaded_files_into_query("Look", [("a&b<c>.pdf", "_uploaded/ab.pdf")])

        assert isinstance(result, str)
        assert '  <file name="a&amp;b&lt;c&gt;.pdf" workspace_path="_uploaded/ab.pdf"/>' in result

    def test_multimodal_query_appends_to_text_part(self) -> None:
        query = [{"type": "text", "text": "Original question"}]
        synced = [("doc.pdf", "_uploaded/doc.pdf")]

        result = inject_uploaded_files_into_query(query, synced)

        assert isinstance(result, list)
        text_part = result[0]["text"]
        assert "Original question" in text_part
        assert "<uploaded_files_in_workspace>" in text_part

    def test_files_with_no_workspace_path_are_named_in_a_block_of_their_own(self) -> None:
        result = inject_uploaded_files_into_query("Review these", [], [("big.pdf", "over_sync_budget"), ("b.csv", "copy_failed")])

        assert result == (
            "Review these\n\n"
            "<uploaded_files_not_in_workspace>\n"
            f"{_NOT_COPIED_NOTICE}\n"
            '  <file name="big.pdf" reason="over_sync_budget"/>\n'
            '  <file name="b.csv" reason="copy_failed"/>\n'
            "</uploaded_files_not_in_workspace>"
        )

    def test_the_notice_tells_the_model_there_is_no_path_and_what_to_say(self) -> None:
        assert "could not be copied into the workspace" in _NOT_COPIED_NOTICE
        assert "no path there" in _NOT_COPIED_NOTICE
        assert "What this message already shows of them is still yours to use" in _NOT_COPIED_NOTICE
        assert "tell the user they could not be read" in _NOT_COPIED_NOTICE

    def test_the_listed_files_come_first_and_both_blocks_share_one_separator(self) -> None:
        result = inject_uploaded_files_into_query("Compare", [("a.csv", "_uploaded/a.csv")], [("b.csv", "copy_failed")])

        assert result == (
            "Compare\n\n"
            "<uploaded_files_in_workspace>\n"
            '  <file name="a.csv" workspace_path="_uploaded/a.csv"/>\n'
            "</uploaded_files_in_workspace>\n"
            "<uploaded_files_not_in_workspace>\n"
            f"{_NOT_COPIED_NOTICE}\n"
            '  <file name="b.csv" reason="copy_failed"/>\n'
            "</uploaded_files_not_in_workspace>"
        )

    def test_names_of_files_with_no_path_are_quoted(self) -> None:
        result = inject_uploaded_files_into_query("Look", [], [("a&b<c>.pdf", "copy_failed")])

        assert isinstance(result, str)
        assert '  <file name="a&amp;b&lt;c&gt;.pdf" reason="copy_failed"/>' in result

    def test_a_multimodal_query_gets_the_names_in_its_text_part(self) -> None:
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}

        result = inject_uploaded_files_into_query([{"type": "text", "text": "Edit it"}, image], [], [("a.png", "copy_failed")])

        assert isinstance(result, list)
        assert "<uploaded_files_not_in_workspace>" in result[0]["text"]
        assert result[1] == image


class TestEnrichQueryListsUploads:
    """The production path: what the model receives for an upload, whatever the file's size or type."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", ["manual.pdf", "report.docx", "deck.pptx", "sheet.xlsx"])
    async def test_a_large_document_is_listed_like_any_other_file(self, tmp_path: Path, name: str) -> None:
        uploaded = tmp_path / "_uploaded"
        uploaded.mkdir()
        (uploaded / name).write_bytes(b"x" * _LARGE_UPLOAD_BYTES)
        request = AgentRequest(message_id="m1", query="Summarize it", uploaded_file_ids=["f1"])

        with patch(
            "app.services.agent.params.enrichment.pipeline.sync_uploaded_files_to_workspace",
            new=AsyncMock(return_value=[(name, f"_uploaded/{name}")]),
        ):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert enriched.query == (
            "Summarize it\n\n"
            "<uploaded_files_in_workspace>\n"
            f'  <file name="{name}" workspace_path="_uploaded/{name}"/>\n'
            "</uploaded_files_in_workspace>"
        )

    @pytest.mark.asyncio
    async def test_files_the_sync_could_not_copy_are_named_even_when_it_copied_none(self, tmp_path: Path) -> None:
        async def copy_nothing(
            file_ids: list[str],
            workspace_dir: str,
            always_sync_ids: Collection[str] = (),
            *,
            not_copied: list[tuple[str, str]],
        ) -> list[tuple[str, str]]:
            not_copied.append(("manual.pdf", "over_sync_budget"))
            return []

        request = AgentRequest(message_id="m1", query="Summarize it", uploaded_file_ids=["f1"])

        with patch("app.services.agent.params.enrichment.pipeline.sync_uploaded_files_to_workspace", new=copy_nothing):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert '  <file name="manual.pdf" reason="over_sync_budget"/>' in enriched.query
        assert "<uploaded_files_in_workspace>" not in enriched.query


class TestSanitizeFilename:
    """Tests for _sanitize_filename security."""

    def test_removes_path_separators(self) -> None:
        assert _sanitize_filename("../../etc/passwd") == "passwd"

    def test_removes_null_bytes(self) -> None:
        assert "\0" not in _sanitize_filename("file\0name.pdf")

    def test_handles_windows_backslash(self) -> None:
        result = _sanitize_filename("C:\\Users\\doc.pdf")
        assert "\\" not in result

    def test_empty_name_returns_unnamed(self) -> None:
        assert _sanitize_filename("") == "unnamed_file"

    def test_normal_filename_unchanged(self) -> None:
        assert _sanitize_filename("report.pdf") == "report.pdf"
