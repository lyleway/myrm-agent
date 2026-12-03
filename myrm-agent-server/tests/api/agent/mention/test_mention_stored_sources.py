"""Uploaded files and parsed documents behind the @-mention references.

[INPUT]
- app.services.agent.params.mention (POS: stored-file handler and document parser)
- app.services.agent.params.mention.documents (POS: Office/PDF text extraction)

[OUTPUT]
- Branch coverage for inline text, parsed documents, binary uploads and the missing/oversize/undecodable paths
- Which of those paths leave the file readable only from the workspace, and how the handler and the pipeline report it

[POS]
A stored upload degrades to a description instead of failing the turn; these tests pin each degradation.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention import MentionContext
from app.services.agent.params.mention import documents as mention_documents
from app.services.agent.params.mention.references import stored_file as mention_stored_file
from app.services.agent.params.models import MentionReferenceRequest


def _stored_service(
    *,
    filename: str = "scan.pdf",
    size: int = 2048,
    content: object = b"%PDF-1.4",
) -> SimpleNamespace:
    stored = SimpleNamespace(filename=filename, size=size, storage_path="uploads/f/scan.pdf")
    service = SimpleNamespace(
        get_file_by_id=AsyncMock(return_value=stored),
        get_file_content_by_path=AsyncMock(return_value=content),
    )
    return SimpleNamespace(service=service, ref=MentionReferenceRequest(type="uploaded_file", file_id="f1", label=filename))


@pytest.mark.asyncio
async def test_stored_file_part_inlines_plain_text(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stored_service(filename="notes.txt", content=b"hello")
    monkeypatch.setattr("app.core.storage.files_service", stored.service)

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "hello" in fragment.part
    assert fragment.consumed_bytes > 0
    assert fragment.needs_workspace_copy is False


@pytest.mark.asyncio
async def test_stored_file_part_reports_missing_content(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stored_service(content=None)
    monkeypatch.setattr("app.core.storage.files_service", stored.service)

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "file content not found" in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is False


@pytest.mark.asyncio
async def test_stored_file_part_inlines_an_office_document(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stored_service(filename="report.docx", content=b"PK")
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    monkeypatch.setattr(mention_stored_file, "_parse_stored_document", AsyncMock(return_value="body"))

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "body" in fragment.part
    assert fragment.consumed_bytes > 0
    assert fragment.needs_workspace_copy is False


@pytest.mark.asyncio
async def test_stored_file_part_reports_a_parsed_document_too_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = _stored_service(filename="report.docx", content=b"PK")
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    monkeypatch.setattr(mention_stored_file, "_parse_stored_document", AsyncMock(return_value="body"))
    monkeypatch.setattr(mention_stored_file, "_can_inline", lambda *args: False)

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "Document too large" in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is True


@pytest.mark.asyncio
async def test_stored_file_part_describes_a_binary_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stored_service(filename="photo.png", content=b"\x89PNG")
    monkeypatch.setattr("app.core.storage.files_service", stored.service)

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "Binary file" in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is True


@pytest.mark.asyncio
async def test_stored_file_part_reports_text_too_large_to_inline(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stored_service(filename="notes.txt", content=b"x" * 64)
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    monkeypatch.setattr(mention_stored_file, "_can_inline", lambda *args: False)

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "Content too large to inline" in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is True


@pytest.mark.asyncio
async def test_stored_file_part_falls_back_to_binary_when_content_cannot_decode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = _stored_service(filename="notes.txt", content=SimpleNamespace())
    monkeypatch.setattr("app.core.storage.files_service", stored.service)

    fragment = await mention._stored_file_part(stored.ref, 0)

    assert "Binary file" in fragment.part
    assert fragment.needs_workspace_copy is True


@pytest.mark.asyncio
async def test_parse_stored_document_uses_the_office_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mention_documents, "_parse_document", lambda path, ext: "parsed")

    assert await mention._parse_stored_document(b"PK", ".docx", "report.docx") == "parsed"


@pytest.mark.asyncio
async def test_parse_stored_document_survives_an_unlink_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mention_documents, "_parse_document", lambda path, ext: "parsed")

    def _raise(path: str) -> None:
        raise OSError("unlink boom")

    monkeypatch.setattr(mention_documents.os, "unlink", _raise)

    assert await mention._parse_stored_document(b"PK", ".docx", "report.docx") == "parsed"


@pytest.mark.asyncio
async def test_parse_stored_document_returns_none_when_the_parser_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(path: str, ext: str) -> str:
        raise RuntimeError("broken package")

    monkeypatch.setattr(mention_documents, "_parse_document", _boom)

    assert await mention._parse_stored_document(b"PK", ".docx", "report.docx") is None


def test_parse_document_returns_none_when_the_harness_parser_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Parser:
        def _parse_sync(self, path: str) -> str:
            raise RuntimeError("cannot parse")

    monkeypatch.setattr("myrm_agent_harness.toolkits.file_parsers.DocxParser", _Parser)

    assert mention._parse_document("report.docx", ".docx") is None


def test_stored_file_part_reports_a_reference_without_a_file_id() -> None:
    ref = MentionReferenceRequest(type="uploaded_file", label="scan.pdf")

    import asyncio

    fragment = asyncio.run(mention._stored_file_part(ref, 0))

    assert "missing file_id" in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is False


@pytest.mark.asyncio
async def test_stored_file_part_reports_a_vanished_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    service = SimpleNamespace(get_file_by_id=AsyncMock(return_value=None), get_file_content_by_path=AsyncMock())
    monkeypatch.setattr("app.core.storage.files_service", service)
    ref = MentionReferenceRequest(type="uploaded_file", file_id="gone", label="scan.pdf")

    fragment = await mention._stored_file_part(ref, 0)

    assert "file not found" in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is False


@pytest.mark.asyncio
async def test_a_stored_file_over_the_total_budget_is_recorded_for_a_workspace_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stored = _stored_service(filename="notes.txt", content=b"small")
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    ctx = MentionContext(workspace_real=str(tmp_path), total_bytes=mention._MENTION_MAX_TOTAL_BYTES)

    await mention_stored_file.stored_file_part(stored.ref, ctx)

    assert "Content too large to inline" in ctx.parts[0]
    assert ctx.unread_stored_file_ids == ["f1"]
    assert ctx.total_bytes == mention._MENTION_MAX_TOTAL_BYTES


@pytest.mark.asyncio
async def test_an_inlined_stored_file_is_not_recorded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    stored = _stored_service(filename="notes.txt", content=b"hello")
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    ctx = MentionContext(workspace_real=str(tmp_path))

    await mention_stored_file.stored_file_part(stored.ref, ctx)

    assert "hello" in ctx.parts[0]
    assert ctx.unread_stored_file_ids == []
    assert ctx.total_bytes == 5


@pytest.mark.asyncio
async def test_a_stored_file_that_cannot_be_read_from_storage_is_not_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stored = _stored_service(content=None)
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    ctx = MentionContext(workspace_real=str(tmp_path))

    await mention_stored_file.stored_file_part(stored.ref, ctx)

    assert "file content not found" in ctx.parts[0]
    assert ctx.unread_stored_file_ids == []


@pytest.mark.asyncio
async def test_the_pipeline_hands_back_the_stored_files_its_block_could_not_carry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stored = _stored_service(filename="notes.txt", content=b"x" * 64)
    monkeypatch.setattr("app.core.storage.files_service", stored.service)
    monkeypatch.setattr(mention_stored_file, "_can_inline", lambda *args: False)
    unread: list[str] = []

    block, _warnings, _tokens = await mention._build_mention_reference_context(
        [stored.ref], str(tmp_path), unread_stored_file_ids=unread
    )

    assert "Content too large to inline" in block
    assert unread == ["f1"]
