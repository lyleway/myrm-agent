"""Which ingestion sources are local paths, and which file a path names.

A source is a path by how it is spelled; whether a file exists there only decides between reading it and the
error that says no file is there. Text must never be taken for a path, and a path must never be taken for text.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.toolkits.wiki.source_loader import SourceLoadError, looks_like_path, resolve_local_source
from tests.support.network_path_probe import REFUSED_ON_EVERY_HOST, forbid_touching

_ANY_PATH_SPELLING = [
    "/etc/hosts",
    "/workspace/docs/spec.md",
    "/Users/me/My Documents/report.pdf",
    "/does/not/exist.md",
    "~",
    "~/notes.md",
    "./notes.md",
    "../up/notes",
    r".\notes.md",
    "C:/Users/me/a.docx",
    r"C:\Users\me\a.docx",
    r"\rooted\on\the\drive",
    r"\\host\share\a.md",
    "notes.md",
    "docs/spec.pdf",
    "REPORT.PDF",
    "  /etc/hosts  ",
]

_TEXT_SPELLING = [
    "",
    "   ",
    "https://example.com/a.md",
    "http://example.com/a",
    "a line of pasted text\nand another one",
    "/title\n/notes.md",
    "/" + "x" * 300,
    "```\n/etc/hosts\n```",
    "see notes.md for details",
    "file with spaces.txt",
    "~5% of users churn after day 3",
    "~$report.docx is an Office lock file",
    "Hello",
    "3.14",
    "v2.0 shipped",
    "example.com",
    "Dr. Smith",
    "e.g.",
    ".md",
]


@pytest.fixture
def workspace(tmp_path: Path) -> Iterator[Path]:
    """A workspace root bound to the run, away from the process directory."""
    root = tmp_path / "workspace"
    root.mkdir()
    token = workspace_root_var.set(str(root))
    yield root
    workspace_root_var.reset(token)


def _asked_of_the_filesystem(monkeypatch: pytest.MonkeyPatch, source: str) -> list[str]:
    """Record every filesystem call made on the text of ``source``; a blank source has no text to look for."""
    return forbid_touching(monkeypatch, marker=source.strip() or "\0")


class TestLooksLikePath:
    @pytest.mark.parametrize("source", _ANY_PATH_SPELLING)
    def test_a_path_spelling_is_a_path_whether_or_not_a_file_is_there(
        self, source: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked = _asked_of_the_filesystem(monkeypatch, source)

        assert looks_like_path(source)
        assert asked == []

    @pytest.mark.parametrize("source", _TEXT_SPELLING)
    def test_text_and_urls_are_not_paths(self, source: str, monkeypatch: pytest.MonkeyPatch) -> None:
        asked = _asked_of_the_filesystem(monkeypatch, source)

        assert not looks_like_path(source)
        assert asked == []


class TestResolveLocalSource:
    @pytest.mark.parametrize("source", _TEXT_SPELLING)
    async def test_text_and_urls_name_no_file(self, source: str, monkeypatch: pytest.MonkeyPatch) -> None:
        asked = _asked_of_the_filesystem(monkeypatch, source)

        assert await resolve_local_source(source) is None
        assert asked == []

    async def test_an_absolute_path_names_its_file(self, tmp_path: Path) -> None:
        path = tmp_path / "notes.md"
        path.write_text("hello", encoding="utf-8")

        assert await resolve_local_source(str(path)) == path.resolve()

    async def test_surrounding_whitespace_is_not_part_of_the_path(self, tmp_path: Path) -> None:
        path = tmp_path / "notes.md"
        path.write_text("hello", encoding="utf-8")

        assert await resolve_local_source(f"  {path}\n") == path.resolve()

    async def test_a_relative_path_is_read_from_the_workspace_root_not_the_process_directory(
        self, workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (workspace / "docs").mkdir()
        (workspace / "docs" / "notes.md").write_text("workspace notes", encoding="utf-8")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "docs").mkdir()
        (elsewhere / "docs" / "notes.md").write_text("process directory notes", encoding="utf-8")
        monkeypatch.chdir(elsewhere)

        assert await resolve_local_source("docs/notes.md") == (workspace / "docs" / "notes.md").resolve()

    async def test_the_container_alias_of_the_workspace_names_the_workspace(self, workspace: Path) -> None:
        (workspace / "notes.md").write_text("workspace notes", encoding="utf-8")

        assert await resolve_local_source("/workspace/notes.md") == (workspace / "notes.md").resolve()

    async def test_a_relative_path_without_a_bound_workspace_is_read_from_the_process_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "notes.md").write_text("process directory notes", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        assert await resolve_local_source("notes.md") == (tmp_path / "notes.md").resolve()

    async def test_a_home_spelling_names_a_file_below_the_home_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        (home / "notes.md").write_text("home notes", encoding="utf-8")
        monkeypatch.setenv("HOME", str(home))

        assert await resolve_local_source("~/notes.md") == (home / "notes.md").resolve()

    @pytest.mark.parametrize(
        "source", ["/does/not/exist.md", "docs/missing.pdf", "./missing", "~/missing.md", "docs/a\x00b.md"]
    )
    async def test_a_path_with_no_file_is_an_error_that_says_how_to_ingest_text(
        self, source: str, workspace: Path
    ) -> None:
        with pytest.raises(SourceLoadError, match="No file exists at") as error:
            await resolve_local_source(source)

        assert source in str(error.value)
        assert "workspace root" in str(error.value)
        assert "ingest this text itself" in str(error.value)

    @pytest.mark.parametrize("spelling", REFUSED_ON_EVERY_HOST.values(), ids=REFUSED_ON_EVERY_HOST.keys())
    async def test_a_network_path_is_refused_on_its_text(self, spelling: str, monkeypatch: pytest.MonkeyPatch) -> None:
        touches = forbid_touching(monkeypatch)

        with pytest.raises(SourceLoadError, match="Network share and NT namespace paths"):
            await resolve_local_source(spelling)

        assert touches == []

    async def test_the_filesystem_is_asked_off_the_event_loop(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "notes.md"
        path.write_text("hello", encoding="utf-8")
        real_exists = Path.exists
        threads: list[threading.Thread] = []

        def recording_exists(self: Path) -> bool:
            threads.append(threading.current_thread())
            return real_exists(self)

        monkeypatch.setattr(Path, "exists", recording_exists)

        await resolve_local_source(str(path))

        assert threads
        assert threading.main_thread() not in threads
