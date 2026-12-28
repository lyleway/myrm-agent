"""Binary content is recognised from its bytes, so the @-mention readers never inline it as replacement characters.

[INPUT]
- app.services.agent.params.mention (POS: mention handlers and budget constants)
- app.services.agent.params.mention.references (POS: workspace and stored file readers under test)

[OUTPUT]
- Binary content of any name, read from the workspace or from storage, becomes a metadata block with no content
- The edges of the probe: text that only looks unusual stays text, UTF-16 is binary, a NUL past the probe window is read
  as text, office documents are parsed without being probed, and an over-budget text file names the range that reads it

[POS]
The probe is a NUL check on the first 8000 bytes, the window git uses. A text read of binary content yields
replacement characters that cost tokens and carry no content, so these tests pin what the probe catches and what it
deliberately lets through.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention.references import stored_file as mention_stored_file
from app.services.agent.params.mention.references import workspace_file as mention_workspace_file
from app.services.agent.params.models import MentionReferenceRequest

_BUDGET = mention._MENTION_MAX_INLINE_BYTES
_BINARY = bytes(range(256)) * 200  # 50 KiB; its first byte is a NUL


def _stored_service(filename: str, content: bytes) -> SimpleNamespace:
    stored = SimpleNamespace(filename=filename, size=len(content), storage_path=f"uploads/{filename}")
    return SimpleNamespace(
        get_file_by_id=AsyncMock(return_value=stored),
        get_file_content_by_path=AsyncMock(return_value=content),
    )


@pytest.mark.parametrize("name", ["blob.dat", "extensionless", "archive.custom"])
def test_workspace_binary_content_is_a_metadata_block_whatever_its_name(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_bytes(_BINARY)

    part, consumed = mention._workspace_file_part(str(tmp_path / name), name, None, None, 0)

    assert 'type="binary"' in part
    assert "not inlined; use file_read_tool for images, video, PDF or Office documents." in part
    assert "\ufffd" not in part
    assert consumed == 0


def test_a_line_range_of_workspace_binary_content_is_refused(tmp_path: Path) -> None:
    (tmp_path / "blob.dat").write_bytes(_BINARY)

    part, consumed = mention._workspace_file_part(str(tmp_path / "blob.dat"), "blob.dat", 1, 3, 0)

    assert 'type="binary"' in part
    assert consumed == 0


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"{\\rtf1\\ansi\\deff0 Hello world.}", id="rtf"),
        pytest.param(b"line one\nline two\n\x1a", id="ctrl-z-end-marker"),
        pytest.param("中文 UTF-8 text\n".encode(), id="utf-8"),
    ],
)
def test_text_that_only_looks_unusual_stays_text(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "note.txt").write_bytes(content)

    part, consumed = mention._workspace_file_part(str(tmp_path / "note.txt"), "note.txt", None, None, 0)

    assert 'type="text"' in part
    assert consumed == len(content)


def test_utf16_text_is_binary_because_its_ascii_characters_are_nul_interleaved(tmp_path: Path) -> None:
    (tmp_path / "table.csv").write_bytes("id,name\n1,alpha\n".encode("utf-16"))

    part, consumed = mention._workspace_file_part(str(tmp_path / "table.csv"), "table.csv", None, None, 0)

    assert 'type="binary"' in part
    assert consumed == 0


@pytest.mark.parametrize(
    ("nul_index", "expected_type"),
    [pytest.param(7999, "binary", id="last-probed-byte"), pytest.param(8000, "text", id="first-unprobed-byte")],
)
def test_the_probe_window_is_the_first_8000_bytes_as_in_git(tmp_path: Path, nul_index: int, expected_type: str) -> None:
    (tmp_path / "edge.txt").write_bytes(b"a" * nul_index + b"\x00" + b"b" * 500)

    part, _ = mention._workspace_file_part(str(tmp_path / "edge.txt"), "edge.txt", None, None, 0)

    assert f'type="{expected_type}"' in part


def test_an_office_document_is_parsed_even_when_it_holds_nul_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "report.docx").write_bytes(b"PK\x03\x04" + b"\x00" * 64)
    monkeypatch.setattr(mention_workspace_file, "_parse_document", lambda path, ext: "report body")

    part, consumed = mention._workspace_file_part(str(tmp_path / "report.docx"), "report.docx", None, None, 0)

    assert 'type="document"' in part
    assert "report body" in part
    assert consumed > 0


def test_a_workspace_text_file_over_the_budget_names_the_line_range_that_reads_it(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_text("x" * (_BUDGET + 1), encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(tmp_path / "big.txt"), "big.txt", None, None, 0)

    assert (
        "Content too large to inline (over 100.0KB), "
        "use file_read_tool with a line range (path:start-end) to read part of it." in part
    )
    assert consumed == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["upload.dat", "upload"])
async def test_stored_binary_content_is_a_metadata_block_with_a_workspace_copy(
    monkeypatch: pytest.MonkeyPatch, filename: str
) -> None:
    monkeypatch.setattr("app.core.storage.files_service", _stored_service(filename, _BINARY))
    ref = MentionReferenceRequest(type="uploaded_file", file_id="f1", label=filename)

    fragment = await mention._stored_file_part(ref, 0)

    assert 'type="binary"' in fragment.part
    assert "not inlined; use file_read_tool for images, video, PDF or Office documents." in fragment.part
    assert "\ufffd" not in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is True


@pytest.mark.asyncio
async def test_a_stored_office_document_is_parsed_even_when_it_holds_nul_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.core.storage.files_service", _stored_service("report.docx", b"PK\x03\x04" + b"\x00" * 64))
    monkeypatch.setattr(mention_stored_file, "_parse_stored_document", AsyncMock(return_value="report body"))
    ref = MentionReferenceRequest(type="uploaded_file", file_id="f1", label="report.docx")

    fragment = await mention._stored_file_part(ref, 0)

    assert 'type="document"' in fragment.part
    assert "report body" in fragment.part
    assert fragment.needs_workspace_copy is False


@pytest.mark.asyncio
async def test_a_stored_text_file_over_the_budget_names_the_line_range_that_reads_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.core.storage.files_service", _stored_service("big.txt", b"x" * (_BUDGET + 1)))
    ref = MentionReferenceRequest(type="uploaded_file", file_id="f1", label="big.txt")

    fragment = await mention._stored_file_part(ref, 0)

    assert "use file_read_tool with a line range (path:start-end) to read part of it." in fragment.part
    assert fragment.consumed_bytes == 0
    assert fragment.needs_workspace_copy is True
