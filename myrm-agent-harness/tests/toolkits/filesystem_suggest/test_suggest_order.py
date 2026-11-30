"""Workspace suggestions rank first and judge a candidate's safety only when it is next in line to be returned.

Every case holds the suggestions to those of a reference that judges all candidates first, and counts the verdicts: a
query that matches thousands of files costs one verdict per returned suggestion plus one per rejected candidate ranked
ahead of them.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.path import safe_join_path
from myrm_agent_harness.toolkits.filesystem_suggest import (
    WorkspacePathSuggestion,
    WorkspaceSuggestionOptions,
    suggest_workspace_paths,
)
from myrm_agent_harness.toolkits.filesystem_suggest import suggest as suggest_module
from myrm_agent_harness.toolkits.filesystem_suggest.indexer import WorkspacePathIndexer
from myrm_agent_harness.toolkits.filesystem_suggest.models import WorkspaceSuggestionKind

CREDENTIALS_PER_FOLDER = 25
CREDENTIAL_FOLDERS = ("a_keys", "big")
BENIGN_PER_FOLDER = 60
BENIGN_FOLDERS = ("z_docs", "big")
OTHER = 200
DIRECTORIES = 20


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Credential files that rank ahead of the ordinary files a query matches, and many more files that match nothing."""
    for folder in {*CREDENTIAL_FOLDERS, *BENIGN_FOLDERS, "m_misc"}:
        (tmp_path / folder).mkdir(exist_ok=True)
    for folder in CREDENTIAL_FOLDERS:
        for index in range(CREDENTIALS_PER_FOLDER):
            (tmp_path / folder / f"key_{index:02d}.pem").write_text("-----BEGIN-----")
    for folder in BENIGN_FOLDERS:
        for index in range(BENIGN_PER_FOLDER):
            (tmp_path / folder / f"keyboard_{index:02d}.txt").write_text("x" * (index + 1))
    for index in range(OTHER):
        (tmp_path / "m_misc" / f"note_{index:03d}.md").write_text("n")
    for index in range(DIRECTORIES):
        (tmp_path / "big" / f"keydir_{index:02d}").mkdir()
    (tmp_path / "big" / ".hidden_key").write_text("h")
    # Equal scores that the length of the path and the case of the name must break.
    (tmp_path / "big" / "alpha.txt").write_text("a")
    (tmp_path / "big" / "Bravo.txt").write_text("b")
    (tmp_path / "aa_long_folder_name").mkdir()
    (tmp_path / "aa_long_folder_name" / "readme.md").write_text("r")
    (tmp_path / "z").mkdir()
    (tmp_path / "z" / "readme.md").write_text("r")
    # One name per match tier of the query "tier", best first: exact, prefix, word, substring, subsequence.
    (tmp_path / "tiers").mkdir()
    for name in ("tier", "tier.txt", "the_tier.txt", "frontier.txt", "t_i_e_r.txt"):
        (tmp_path / "tiers" / name).write_text("t")
    WorkspacePathIndexer.clear_cache(tmp_path)
    return tmp_path


@pytest.fixture
def verdicts(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The paths the safety rules were asked about, in order."""
    asked: list[Path] = []
    judge = suggest_module._blocked_path

    def counting(path: Path) -> bool:
        asked.append(path)
        return judge(path)

    monkeypatch.setattr(suggest_module, "_blocked_path", counting)
    return asked


def _judged_first_in_file_mode(
    root: Path, query: str, options: WorkspaceSuggestionOptions
) -> list[WorkspacePathSuggestion]:
    """File mode with the safety verdict of every visible candidate taken before the ranking."""
    ranked: list[tuple[int, str, WorkspacePathSuggestion]] = []
    for rel_path in WorkspacePathIndexer.list_files(root):
        basename = os.path.basename(rel_path)
        if not suggest_module._visible_for_query(basename, query, options.include_hidden):
            continue
        full_path = root / rel_path
        if suggest_module._blocked_path(full_path):
            continue
        rank = suggest_module.rank_basename(basename, query)
        if rank is None:
            continue
        tier, score, ranges = rank
        ranked.append(
            (
                score,
                rel_path,
                WorkspacePathSuggestion(
                    kind="file",
                    relative_path=rel_path,
                    basename=basename,
                    directory=os.path.dirname(rel_path),
                    score_tier=tier,
                    score=score,
                    match_ranges=ranges,
                    size=suggest_module._file_size(full_path),
                ),
            )
        )
    ranked.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    return [item[2] for item in ranked[: options.limit]]


def _judged_first_in_path_mode(
    root: Path, query: str, options: WorkspaceSuggestionOptions
) -> list[WorkspacePathSuggestion]:
    """Path mode with the safety verdict and the size of every child taken before the ranking."""
    path_query = query.lstrip("/")
    parent_part, needle = path_query.rsplit("/", 1) if "/" in path_query else ("", path_query)
    parent = safe_join_path(root, parent_part or ".")
    suggestions: list[WorkspacePathSuggestion] = []
    for child in parent.iterdir():
        if suggest_module._blocked_path(child):
            continue
        kind: WorkspaceSuggestionKind = "directory" if child.is_dir() else "file"
        if options.kind != "any" and kind != options.kind:
            continue
        if not suggest_module._visible_for_query(child.name, needle, options.include_hidden):
            continue
        rank = suggest_module.rank_basename(child.name, needle)
        if rank is None:
            continue
        tier, score, ranges = rank
        rel = child.relative_to(root).as_posix()
        suggestions.append(
            WorkspacePathSuggestion(
                kind=kind,
                relative_path=rel,
                basename=child.name,
                directory=os.path.dirname(rel),
                score_tier="path" if not needle else tier,
                score=score,
                match_ranges=ranges,
                size=suggest_module._file_size(child) if kind == "file" else None,
            )
        )
    suggestions.sort(key=lambda item: (item.kind != "directory", -item.score, item.basename.lower()))
    return suggestions[: options.limit]


FILE_MODE_QUERIES = ["", "key", "keyboard", "note", "md", "k", "pem", "readme", "tier", "zzzz", ".hidden"]
PATH_MODE_QUERIES = ["big/", "big/key", "big/keyboard", "big/keydir", "big/zzzz", "big/.hidden", "./big/", "tiers/tier"]


@pytest.mark.parametrize("limit", [5, 30])
@pytest.mark.parametrize("query", FILE_MODE_QUERIES)
def test_file_mode_returns_what_judging_every_candidate_first_would_return(
    workspace: Path, query: str, limit: int
) -> None:
    options = WorkspaceSuggestionOptions(limit=limit)

    assert suggest_workspace_paths(workspace, query, options) == _judged_first_in_file_mode(workspace, query, options)


@pytest.mark.parametrize("include_hidden", [False, True])
@pytest.mark.parametrize("kind", ["any", "file", "directory"])
@pytest.mark.parametrize("query", PATH_MODE_QUERIES)
def test_path_mode_returns_what_judging_every_child_first_would_return(
    workspace: Path, query: str, kind: WorkspaceSuggestionKind, include_hidden: bool
) -> None:
    options = WorkspaceSuggestionOptions(limit=30, kind=kind, include_hidden=include_hidden)

    assert suggest_workspace_paths(workspace, query, options) == _judged_first_in_path_mode(workspace, query, options)


@pytest.mark.parametrize("query", ["tier", "tiers/tier"])
def test_the_better_match_tier_comes_first(workspace: Path, query: str) -> None:
    results = suggest_workspace_paths(workspace, query, WorkspaceSuggestionOptions(limit=5))

    assert [item.basename for item in results] == ["tier", "tier.txt", "the_tier.txt", "frontier.txt", "t_i_e_r.txt"]
    assert [item.score_tier for item in results] == ["exact", "prefix", "word", "substring", "subsequence"]


def test_file_mode_judges_only_as_many_candidates_as_it_returns_plus_the_rejected_ahead_of_them(
    workspace: Path, verdicts: list[Path]
) -> None:
    results = suggest_workspace_paths(workspace, "note", WorkspaceSuggestionOptions(limit=20))

    assert len(results) == 20
    assert len(verdicts) == 20


def test_file_mode_pays_for_the_credential_files_ranked_ahead_of_the_page_and_no_more(
    workspace: Path, verdicts: list[Path]
) -> None:
    results = suggest_workspace_paths(workspace, "key", WorkspaceSuggestionOptions(limit=20))

    credentials = len(CREDENTIAL_FOLDERS) * CREDENTIALS_PER_FOLDER
    matches = credentials + len(BENIGN_FOLDERS) * BENIGN_PER_FOLDER
    assert [item.basename for item in results] == [f"keyboard_{index:02d}.txt" for index in range(20)]
    assert len(verdicts) == credentials + 20
    assert len(verdicts) < matches


def test_file_mode_judges_nothing_when_nothing_matches(workspace: Path, verdicts: list[Path]) -> None:
    assert suggest_workspace_paths(workspace, "zzzz", WorkspaceSuggestionOptions(limit=20)) == []
    assert verdicts == []


def test_path_mode_judges_only_as_many_children_as_it_returns_plus_the_rejected_ahead_of_them(
    workspace: Path, verdicts: list[Path]
) -> None:
    results = suggest_workspace_paths(workspace, "big/key", WorkspaceSuggestionOptions(limit=30))

    # The directories come first, then the credential files that are refused, then the ordinary files.
    assert len(results) == 30
    assert len(verdicts) == DIRECTORIES + CREDENTIALS_PER_FOLDER + (30 - DIRECTORIES)


def test_path_mode_reads_the_size_of_the_returned_files_only(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sized: list[Path] = []
    measure = suggest_module._file_size

    def measuring(path: Path) -> int | None:
        sized.append(path)
        return measure(path)

    monkeypatch.setattr(suggest_module, "_file_size", measuring)

    results = suggest_workspace_paths(workspace, "big/keyboard", WorkspaceSuggestionOptions(limit=10, kind="file"))

    assert len(results) == 10
    assert len(sized) == 10


def test_file_mode_reads_the_size_of_the_returned_files_only(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sized: list[Path] = []
    measure = suggest_module._file_size

    def measuring(path: Path) -> int | None:
        sized.append(path)
        return measure(path)

    monkeypatch.setattr(suggest_module, "_file_size", measuring)

    results = suggest_workspace_paths(workspace, "note", WorkspaceSuggestionOptions(limit=7))

    assert len(results) == 7
    assert len(sized) == 7
