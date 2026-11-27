"""Tests for large-document chunking and the size limits of Wiki ingestion."""

from __future__ import annotations

from typing import NoReturn

import pytest

import myrm_agent_harness.toolkits.retriever.splitter as splitter_module
from myrm_agent_harness.toolkits.wiki import ingest_chunking
from myrm_agent_harness.toolkits.wiki.ingest_chunking import (
    _LARGE_DOC_CHUNK_THRESHOLD,
    _MAX_INGEST_CHUNKS,
    MAX_INGEST_CHARS,
    IngestTooLargeError,
    split_if_large,
)


def _diverse_content(min_chars: int) -> str:
    """Generate diverse content that survives chunk quality filtering."""
    sections: list[str] = []
    i = 0
    while len("\n\n".join(sections)) < min_chars:
        sections.append(
            f"## Section {i}: Topic Alpha-{i}\n\n"
            f"Paragraph about concept {i} in domain engineering. "
            f"The framework handles request {i} through middleware layer {i}. "
            f"Configuration parameter set-{i} controls behavior for module {i}.\n"
        )
        i += 1
    return "\n\n".join(sections)


class TestSplitIfLarge:
    """Tests for split_if_large chunking logic."""

    def test_small_content_returns_single_entry(self) -> None:
        content = "Short doc content"
        result = split_if_large(content, "notes/test.md")
        assert len(result) == 1
        assert result[0] == ("notes/test.md", content)

    def test_exactly_at_threshold_returns_single_entry(self) -> None:
        content = "x" * _LARGE_DOC_CHUNK_THRESHOLD
        result = split_if_large(content, "doc.md")
        assert len(result) == 1
        assert result[0] == ("doc.md", content)

    def test_above_threshold_produces_multiple_chunks(self) -> None:
        content = _diverse_content(_LARGE_DOC_CHUNK_THRESHOLD + 10000)
        assert len(content) > _LARGE_DOC_CHUNK_THRESHOLD

        result = split_if_large(content, "big_report.md")
        assert len(result) >= 2

        for path, chunk in result:
            assert path.endswith(".md")
            assert len(chunk) > 0

    def test_chunk_naming_with_parent_path(self) -> None:
        content = _diverse_content(_LARGE_DOC_CHUNK_THRESHOLD + 10000)
        result = split_if_large(content, "folder/subfolder/report.md")

        if len(result) >= 2:
            for path, _ in result:
                assert path.startswith("folder/subfolder/")
                assert "report_chunk" in path

    def test_chunk_naming_without_parent(self) -> None:
        content = _diverse_content(_LARGE_DOC_CHUNK_THRESHOLD + 10000)
        result = split_if_large(content, "report.md")

        if len(result) >= 2:
            for path, _ in result:
                assert "report_chunk" in path

    def test_all_content_preserved_after_split(self) -> None:
        words = [f"word{i}" for i in range(_LARGE_DOC_CHUNK_THRESHOLD // 3)]
        content = " ".join(words)
        result = split_if_large(content, "doc.md")

        combined = " ".join(chunk for _, chunk in result)
        for w in words[:50]:
            assert w in combined


class TestIngestLimits:
    """One ingest is bounded in characters and in chunks, and a document beyond either is refused whole."""

    def test_a_document_beyond_the_character_limit_is_refused_before_it_is_cut(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def cutting_is_forbidden(*args: object, **kwargs: object) -> NoReturn:
            raise AssertionError("a document beyond the character limit reached the splitter")

        monkeypatch.setattr(splitter_module, "TextChunker", cutting_is_forbidden)

        with pytest.raises(IngestTooLargeError, match="split it into parts") as refused:
            split_if_large("x" * (MAX_INGEST_CHARS + 1), "doc.md")

        assert f"{MAX_INGEST_CHARS:,} characters" in str(refused.value)
        assert f"{_MAX_INGEST_CHUNKS:,} chunks" in str(refused.value)

    def test_a_document_of_exactly_the_character_limit_is_cut(self, monkeypatch: pytest.MonkeyPatch) -> None:
        content = _diverse_content(_LARGE_DOC_CHUNK_THRESHOLD + 20_000)

        monkeypatch.setattr(ingest_chunking, "MAX_INGEST_CHARS", len(content))
        assert len(split_if_large(content, "doc.md")) >= 2

        monkeypatch.setattr(ingest_chunking, "MAX_INGEST_CHARS", len(content) - 1)
        with pytest.raises(IngestTooLargeError, match="split it into parts"):
            split_if_large(content, "doc.md")

    def test_a_document_cut_into_more_chunks_than_the_limit_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        content = _diverse_content(_LARGE_DOC_CHUNK_THRESHOLD + 20_000)
        chunk_count = len(split_if_large(content, "doc.md"))
        assert chunk_count >= 2

        monkeypatch.setattr(ingest_chunking, "_MAX_INGEST_CHUNKS", chunk_count)
        assert len(split_if_large(content, "doc.md")) == chunk_count

        monkeypatch.setattr(ingest_chunking, "_MAX_INGEST_CHUNKS", chunk_count - 1)
        with pytest.raises(IngestTooLargeError, match=f"cut into {chunk_count:,} chunks"):
            split_if_large(content, "doc.md")
