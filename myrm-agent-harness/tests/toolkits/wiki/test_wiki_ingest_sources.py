"""What wiki_ingest_tool does with each kind of source: a file the agent named, text it pasted, or a size it cannot take.

An agent that names a file must get that file's text, or an error, never a one-line document holding the path.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.documents import Document
from langchain_core.tools import BaseTool

from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.toolkits.retriever.splitter import TextChunker
from myrm_agent_harness.toolkits.wiki import WikiStructure, source_loader

_FETCH_URL = "myrm_agent_harness.toolkits.wiki.wiki_agent_tools.fetch_url_markdown"
_SUCCESS = "Successfully ingested document"
_FAILURE = "Failed to ingest document"
_LONG_DOCUMENT = "A paragraph that makes the document long enough to be cut. " * 3_000


@pytest.fixture
def workspace(tmp_path: Path) -> Iterator[Path]:
    """A workspace root bound to the run, away from the process directory."""
    root = tmp_path / "workspace"
    (root / "docs").mkdir(parents=True)
    token = workspace_root_var.set(str(root))
    yield root
    workspace_root_var.reset(token)


@pytest.fixture
def ingest(wiki_tools: list[BaseTool]) -> BaseTool:
    return next(tool for tool in wiki_tools if tool.name == "wiki_ingest_tool")


def _raw_files(structure: WikiStructure) -> list[Path]:
    return sorted(path for path in structure.raw_dir.rglob("*") if path.is_file())


async def test_a_relative_path_is_ingested_from_the_workspace_root(
    ingest: BaseTool, wiki_structure: WikiStructure, workspace: Path
) -> None:
    (workspace / "docs" / "notes.md").write_text("Real notes of the workspace", encoding="utf-8")

    result = await ingest.ainvoke({"source": "docs/notes.md"})

    assert _SUCCESS in result
    assert [path.read_text(encoding="utf-8") for path in _raw_files(wiki_structure)] == ["Real notes of the workspace"]


async def test_an_absolute_path_is_ingested_as_the_file_it_names(
    ingest: BaseTool, wiki_structure: WikiStructure, tmp_path: Path
) -> None:
    path = tmp_path / "report.md"
    path.write_text("Quarterly report", encoding="utf-8")

    result = await ingest.ainvoke({"source": str(path)})

    assert _SUCCESS in result
    assert (wiki_structure.raw_dir / "report.md").read_text(encoding="utf-8") == "Quarterly report"


@pytest.mark.parametrize("source", ["/no/such/dir/notes.md", "docs/missing.pdf", "./missing", "~/missing-notes.md"])
async def test_a_path_with_no_file_is_an_error_and_writes_nothing(
    ingest: BaseTool, wiki_structure: WikiStructure, workspace: Path, source: str
) -> None:
    result = await ingest.ainvoke({"source": source})

    assert result.startswith(f"{_FAILURE}: No file exists at {source}")
    assert _raw_files(wiki_structure) == []


@pytest.mark.parametrize(
    "source",
    [
        "short note",
        "Meeting notes: ship v2.0 on Friday",
        "see docs/notes.md for the details of the rollout",
        "file with spaces.txt",
        "line one\nline two",
    ],
)
async def test_text_that_is_not_a_path_is_still_ingested_as_text(
    ingest: BaseTool, wiki_structure: WikiStructure, workspace: Path, source: str
) -> None:
    (workspace / "docs" / "notes.md").write_text("A real file that the text only mentions", encoding="utf-8")

    result = await ingest.ainvoke({"source": source})

    assert _SUCCESS in result
    assert [path.read_text(encoding="utf-8") for path in _raw_files(wiki_structure)] == [source]


@pytest.mark.skipif(sys.platform == "win32", reason="creating a symbolic link takes a privilege on Windows")
async def test_a_linked_file_is_named_as_it_was_typed(
    ingest: BaseTool, wiki_structure: WikiStructure, tmp_path: Path
) -> None:
    target = tmp_path / "releases" / "v3.md"
    target.parent.mkdir()
    target.write_text("Release notes of v3", encoding="utf-8")
    link = tmp_path / "latest.md"
    link.symlink_to(target)

    result = await ingest.ainvoke({"source": str(link)})

    assert _SUCCESS in result
    assert (wiki_structure.raw_dir / "latest.md").read_text(encoding="utf-8") == "Release notes of v3"


async def test_a_text_too_large_for_one_ingest_is_refused_and_writes_nothing(
    ingest: BaseTool, wiki_structure: WikiStructure
) -> None:
    result = await ingest.ainvoke({"source": "word " * 500_000})

    assert result.startswith(_FAILURE)
    assert "split" in result
    assert _raw_files(wiki_structure) == []


async def test_a_web_page_too_large_for_one_ingest_is_refused_and_writes_nothing(
    ingest: BaseTool, wiki_structure: WikiStructure
) -> None:
    with patch(_FETCH_URL, new_callable=AsyncMock, return_value="word " * 500_000):
        result = await ingest.ainvoke({"source": "https://example.com/huge"})

    assert result.startswith(_FAILURE)
    assert "split" in result
    assert _raw_files(wiki_structure) == []


async def test_a_file_too_large_for_one_ingest_is_refused_and_writes_nothing(
    ingest: BaseTool, wiki_structure: WikiStructure, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(source_loader, "_MAX_TEXT_FILE_BYTES", 1024)
    path = tmp_path / "huge.log"
    path.write_text("a line of server output\n" * 100, encoding="utf-8")

    result = await ingest.ainvoke({"source": str(path)})

    assert result.startswith(f"{_FAILURE}: huge.log")
    assert "split" in result
    assert _raw_files(wiki_structure) == []


@pytest.fixture
def chunking_threads(monkeypatch: pytest.MonkeyPatch) -> list[threading.Thread]:
    """The threads that cut documents into chunks, recorded as the tool runs."""
    real_chunk_text = TextChunker.chunk_text
    threads: list[threading.Thread] = []

    def recording_chunk_text(
        self: TextChunker, text: str, document_metadata: dict[str, str] | None = None
    ) -> list[Document]:
        threads.append(threading.current_thread())
        return real_chunk_text(self, text, document_metadata)

    monkeypatch.setattr(TextChunker, "chunk_text", recording_chunk_text)
    return threads


async def test_a_large_text_is_cut_off_the_event_loop(
    ingest: BaseTool, chunking_threads: list[threading.Thread]
) -> None:
    result = await ingest.ainvoke({"source": _LONG_DOCUMENT})

    assert _SUCCESS in result
    assert chunking_threads
    assert threading.main_thread() not in chunking_threads


async def test_a_large_web_page_is_cut_off_the_event_loop(
    ingest: BaseTool, chunking_threads: list[threading.Thread]
) -> None:
    with patch(_FETCH_URL, new_callable=AsyncMock, return_value=_LONG_DOCUMENT):
        result = await ingest.ainvoke({"source": "https://example.com/manual"})

    assert _SUCCESS in result
    assert chunking_threads
    assert threading.main_thread() not in chunking_threads
