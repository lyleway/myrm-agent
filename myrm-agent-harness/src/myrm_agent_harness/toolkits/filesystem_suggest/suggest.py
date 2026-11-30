"""
[INPUT]
myrm_agent_harness.core.security.path::is_dangerous_path, is_sensitive_file, safe_join_path (POS: Dangerous-root, sensitive-file and workspace boundary guards)
myrm_agent_harness.toolkits.filesystem_suggest.indexer::WorkspacePathIndexer (POS: Local workspace file enumerator)

[OUTPUT]
rank_basename: ranks a basename against a query.
suggest_workspace_paths: returns root-relative file or directory suggestions.

[POS]
Workspace path suggestion ranker. Applies safe path-mode lookup and GUI-friendly fuzzy ranking over local files.
Ranking comes first and the safety verdict follows in rank order, so a query pays for the page it returns rather than
for every path it matches.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.core.security.path import (
    is_dangerous_path,
    is_sensitive_file,
    safe_join_path,
)
from myrm_agent_harness.toolkits.filesystem_suggest.indexer import WorkspacePathIndexer
from myrm_agent_harness.toolkits.filesystem_suggest.models import (
    WorkspacePathSuggestion,
    WorkspaceScoreTier,
    WorkspaceSuggestionKind,
    WorkspaceSuggestionOptions,
)

_WORD_SPLIT_RE = re.compile(r"[-_.\s]+")


def rank_basename(name: str, query: str) -> tuple[WorkspaceScoreTier, int, list[tuple[int, int]]] | None:
    """Rank ``name`` against ``query``. Higher score is better."""

    if not query:
        return ("substring", 40, [])

    lowered_name = name.lower()
    lowered_query = query.lower()

    if lowered_name == lowered_query:
        return ("exact", 1000, [(0, len(name))])

    if lowered_name.startswith(lowered_query):
        return ("prefix", 900 + len(query), [(0, len(query))])

    word_match = _word_boundary_match(name, lowered_query)
    if word_match is not None:
        return ("word", 800 + len(query), [word_match])

    index = lowered_name.find(lowered_query)
    if index >= 0:
        return ("substring", 700 + len(query), [(index, index + len(query))])

    ranges = _subsequence_ranges(lowered_name, lowered_query)
    if ranges:
        span = ranges[-1][1] - ranges[0][0]
        compactness = max(0, 100 - span)
        return ("subsequence", 500 + compactness, ranges)

    return None


def suggest_workspace_paths(
    root: str | Path,
    query: str,
    options: WorkspaceSuggestionOptions | None = None,
) -> list[WorkspacePathSuggestion]:
    """Suggest files/directories under ``root`` for a GUI mention picker."""

    opts = options or WorkspaceSuggestionOptions()
    root_path = Path(root).expanduser().resolve()
    normalized_query = query.strip()

    if _is_path_mode(normalized_query) or opts.kind == "directory":
        return _suggest_path_mode(root_path, normalized_query, opts)

    matches: list[_Match] = []
    for rel_path in WorkspacePathIndexer.list_files(root_path):
        basename = os.path.basename(rel_path)
        if not _visible_for_query(basename, normalized_query, opts.include_hidden):
            continue
        rank = rank_basename(basename, normalized_query)
        if rank is None:
            continue
        tier, score, ranges = rank
        matches.append(_Match("file", rel_path, basename, tier, score, ranges))

    matches.sort(key=lambda item: (-item.score, len(item.relative_path), item.relative_path))
    return _first_allowed(root_path, matches, opts.limit)


def _suggest_path_mode(
    root: Path,
    query: str,
    options: WorkspaceSuggestionOptions,
) -> list[WorkspacePathSuggestion]:
    path_query = query.lstrip("/")
    if path_query in {"", ".", "./"}:
        parent_part = ""
        needle = ""
    else:
        parent_part, needle = path_query.rsplit("/", 1) if "/" in path_query else ("", path_query)

    try:
        parent = safe_join_path(root, parent_part or ".")
    except ValueError:
        return []
    if not parent.exists() or not parent.is_dir():
        return []

    matches: list[_Match] = []
    for child in parent.iterdir():
        kind: WorkspaceSuggestionKind = "directory" if child.is_dir() else "file"
        if options.kind != "any" and kind != options.kind:
            continue
        if not _visible_for_query(child.name, needle, options.include_hidden):
            continue
        rank = rank_basename(child.name, needle)
        if rank is None:
            continue
        tier, score, ranges = rank
        try:
            rel = child.relative_to(root).as_posix()
        except ValueError:
            continue
        matches.append(_Match(kind, rel, child.name, "path" if not needle else tier, score, ranges))

    matches.sort(key=lambda item: (item.kind != "directory", -item.score, item.basename.lower()))
    return _first_allowed(root, matches, options.limit)


@dataclass(frozen=True, slots=True)
class _Match:
    """A path that matched the query and has not been judged yet."""

    kind: WorkspaceSuggestionKind
    relative_path: str
    basename: str
    tier: WorkspaceScoreTier
    score: int
    ranges: list[tuple[int, int]]


def _first_allowed(root: Path, ranked: list[_Match], limit: int) -> list[WorkspacePathSuggestion]:
    """Judge ``ranked`` best first and stop once ``limit`` paths are allowed.

    A query that matches thousands of paths pays for the page it returns and for the refused paths ranked ahead of
    it, not for every match. A file's size is read for the files returned only.
    """
    page: list[WorkspacePathSuggestion] = []
    for match in ranked:
        if len(page) >= limit:
            break
        full_path = root / match.relative_path
        if _blocked_path(full_path):
            continue
        page.append(
            WorkspacePathSuggestion(
                kind=match.kind,
                relative_path=match.relative_path,
                basename=match.basename,
                directory=os.path.dirname(match.relative_path),
                score_tier=match.tier,
                score=match.score,
                match_ranges=match.ranges,
                size=_file_size(full_path) if match.kind == "file" else None,
            )
        )
    return page


def _word_boundary_match(name: str, lowered_query: str) -> tuple[int, int] | None:
    parts: list[tuple[int, str]] = []
    start = 0
    for token in _WORD_SPLIT_RE.split(name):
        if token:
            token_start = name.find(token, start)
            parts.append((token_start, token))
            start = token_start + len(token)

    for index, char in enumerate(name):
        if index > 0 and char.isupper() and not name[index - 1].isupper():
            parts.append((index, name[index:]))

    for index, token in parts:
        if token.lower().startswith(lowered_query):
            return (index, index + len(lowered_query))
    return None


def _subsequence_ranges(lowered_name: str, lowered_query: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    name_index = 0
    for query_char in lowered_query:
        found_at = lowered_name.find(query_char, name_index)
        if found_at < 0:
            return []
        ranges.append((found_at, found_at + 1))
        name_index = found_at + 1
    return ranges


def _is_path_mode(query: str) -> bool:
    return "/" in query or query.startswith(("./", "../", "~"))


def _visible_for_query(name: str, query: str, include_hidden: bool) -> bool:
    if include_hidden:
        return True
    return not name.startswith(".") or query.startswith(".")


def _blocked_path(path: Path) -> bool:
    path_str = str(path)
    return is_dangerous_path(path_str) or is_sensitive_file(path_str)


def _file_size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None
