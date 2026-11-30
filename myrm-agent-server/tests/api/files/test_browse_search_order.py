"""The file-name search ranks first and judges a file's safety only when it is next in line to be returned.

Each case holds the search to the result of a reference that judges every ranked hit first, and counts the verdicts: a
query that matches thousands of files costs one verdict per returned file plus one per refused file ranked ahead of
them.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from myrm_agent_harness.core.security import path as path_security
from myrm_agent_harness.toolkits.filesystem_suggest import WorkspacePathIndexer, rank_basename

from app.api.files.browse.common import FileSearchResult
from app.api.files.browse.search import _search_files

CREDENTIALS = 25
BENIGN = 60
OTHER = 200


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Credential files that rank ahead of the ordinary files a query matches, and many files that match nothing."""
    for folder in ("a_keys", "z_docs", "m_misc", "tiers", "aa_long_folder_name", "z"):
        (tmp_path / folder).mkdir()
    for index in range(CREDENTIALS):
        (tmp_path / "a_keys" / f"key_{index:02d}.pem").write_text("-----BEGIN-----")
    for index in range(BENIGN):
        (tmp_path / "z_docs" / f"keyboard_{index:02d}.txt").write_text("x" * (index + 1))
    for index in range(OTHER):
        (tmp_path / "m_misc" / f"note_{index:03d}.md").write_text("n")
    # Equal scores that the relative path must break, and one name per match tier of "tier".
    (tmp_path / "aa_long_folder_name" / "readme.md").write_text("r")
    (tmp_path / "z" / "readme.md").write_text("r")
    for name in ("tier", "tier.txt", "the_tier.txt", "frontier.txt", "t_i_e_r.txt"):
        (tmp_path / "tiers" / name).write_text("t")
    WorkspacePathIndexer.clear_cache(tmp_path)
    return tmp_path


@pytest.fixture
def verdicts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The paths the dangerous-root rule was asked about, in order; a file the rule allows is then judged sensitive."""
    asked: list[str] = []
    judge = path_security.is_dangerous_path

    def counting(path: str) -> bool:
        asked.append(path)
        return judge(path)

    monkeypatch.setattr(path_security, "is_dangerous_path", counting)
    return asked


def _judged_every_hit_first(root: Path, query_lower: str, max_results: int) -> list[FileSearchResult]:
    """The search with the safety verdict of every ranked hit taken before the sort and the cut."""
    scored: list[tuple[int, str, Path, str]] = []
    for rel_path in WorkspacePathIndexer.list_files(root):
        name = os.path.basename(rel_path)
        rank = rank_basename(name, query_lower)
        if rank is None:
            continue
        full_path = root / rel_path
        if path_security.is_dangerous_path(str(full_path)) or path_security.is_sensitive_file(str(full_path)):
            continue
        scored.append((rank[1], name, full_path, rel_path))
    scored.sort(key=lambda item: (-item[0], item[3]))
    return [
        FileSearchResult(name=name, path=str(full_path), relative_path=rel_path, size=full_path.stat().st_size)
        for _score, name, full_path, rel_path in scored[:max_results]
    ]


@pytest.mark.parametrize("max_results", [5, 20, 50])
@pytest.mark.parametrize("query", ["", "key", "keyboard", "note", "md", "k", "pem", "readme", "tier", "zzzz"])
def test_the_search_returns_what_judging_every_hit_first_would_return(workspace: Path, query: str, max_results: int) -> None:
    assert _search_files(str(workspace), query, max_results) == _judged_every_hit_first(workspace, query, max_results)


def test_the_better_match_tier_comes_first(workspace: Path) -> None:
    results = _search_files(str(workspace), "tier", 5)

    assert [item.name for item in results] == ["tier", "tier.txt", "the_tier.txt", "frontier.txt", "t_i_e_r.txt"]


def test_equal_scores_are_broken_by_the_relative_path(workspace: Path) -> None:
    results = _search_files(str(workspace), "readme", 5)

    assert [item.relative_path for item in results] == ["aa_long_folder_name/readme.md", "z/readme.md"]


def test_a_query_judges_only_as_many_hits_as_it_returns(workspace: Path, verdicts: list[str]) -> None:
    results = _search_files(str(workspace), "note", 20)

    assert len(results) == 20
    assert len(verdicts) == 20


def test_a_query_pays_for_the_credential_files_ranked_ahead_of_the_page_and_no_more(workspace: Path, verdicts: list[str]) -> None:
    results = _search_files(str(workspace), "key", 20)

    assert [item.name for item in results] == [f"keyboard_{index:02d}.txt" for index in range(20)]
    assert len(verdicts) == CREDENTIALS + 20
    assert len(verdicts) < CREDENTIALS + BENIGN


def test_a_query_without_hits_judges_nothing(workspace: Path, verdicts: list[str]) -> None:
    assert _search_files(str(workspace), "zzzz", 20) == []
    assert verdicts == []


def test_the_size_is_read_for_the_returned_files_only(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sized: list[Path] = []
    stat = Path.stat

    def counting(self: Path, *args: bool, **kwargs: bool) -> os.stat_result:
        sized.append(self)
        return stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", counting)

    results = _search_files(str(workspace), "key", 20)

    assert len(results) == 20
    assert sorted(path.name for path in sized if path.name.startswith("key")) == sorted(item.name for item in results)
