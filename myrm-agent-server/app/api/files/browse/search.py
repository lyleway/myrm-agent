"""[INPUT]
- .common (POS: shared router, models and helpers)
- app.api.files.scan_slot::run_scan (POS: runs a blocking workspace scan off the event loop, one at a time)
- myrm_agent_harness.core.security.path::is_dangerous_path, is_sensitive_file (POS: dangerous-root and sensitive-file verdicts)
- myrm_agent_harness.agent.security.path_security::is_dangerous_path (POS: the same verdict through the `agent.security` import path)
- myrm_agent_harness.toolkits.filesystem_suggest::WorkspacePathIndexer, rank_basename (POS: local workspace file enumerator and basename ranker)

[OUTPUT]
- _search_files, _search_workspace, search_files

[POS]
Workspace browse API: file-name fuzzy search.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import Query
from fastapi.responses import JSONResponse

from app.api.files.scan_slot import run_scan
from app.core.utils.errors import validation_error
from app.core.utils.response_utils import success_response

from .common import (
    _SEARCH_MAX_RESULTS,
    FileSearchResponse,
    FileSearchResult,
    router,
)


def _search_files(
    root: str,
    query_lower: str,
    max_results: int,
) -> list[FileSearchResult]:
    """Retrieve workspace files and perform fuzzy scoring."""
    from myrm_agent_harness.core.security.path import is_dangerous_path, is_sensitive_file
    from myrm_agent_harness.toolkits.filesystem_suggest import WorkspacePathIndexer, rank_basename

    root_path = Path(root).expanduser().resolve()
    all_files = WorkspacePathIndexer.list_files(root_path)

    ranked: list[tuple[int, str, str]] = []
    for rel_path in all_files:
        fname = os.path.basename(rel_path)
        rank = rank_basename(fname, query_lower)
        if rank is None:
            continue
        _tier, score, _ranges = rank
        ranked.append((score, fname, rel_path))

    ranked.sort(key=lambda item: (-item[0], item[2]))

    # Rank first and judge a file only when it is next in line to be returned: a query that matches thousands of files
    # pays for the page it returns and for the refused files ranked ahead of it, not for every match.
    results: list[FileSearchResult] = []
    for _score, fname, rel_path in ranked:
        if len(results) >= max_results:
            break
        full_path = root_path / rel_path
        if is_dangerous_path(str(full_path)) or is_sensitive_file(str(full_path)):
            continue

        try:
            size = full_path.stat().st_size
        except OSError:
            size = None

        results.append(
            FileSearchResult(
                name=fname,
                path=str(full_path),
                relative_path=rel_path,
                size=size,
            )
        )

    return results


def _search_workspace(workspace: str, q: str, limit: int) -> FileSearchResponse:
    """Validate the workspace and search it: all the file-system work of ``/browse/search``, for a worker thread."""
    from myrm_agent_harness.agent.security.path_security import is_dangerous_path

    resolved = os.path.realpath(os.path.expanduser(workspace))

    if is_dangerous_path(resolved):
        raise validation_error(f"Access denied for path: {workspace}")

    if not os.path.isdir(resolved):
        raise validation_error(f"Path is not a directory: {workspace}")

    results = _search_files(resolved, q.strip().lower(), limit)
    return FileSearchResponse(results=results, total=len(results))


@router.get("/browse/search", response_model=None)
async def search_files(
    q: str = Query("", description="Fuzzy search query (matches against file names)"),
    workspace: str = Query(..., description="Workspace root directory"),
    limit: int = Query(_SEARCH_MAX_RESULTS, ge=1, le=50, description="Max results"),
) -> JSONResponse:
    """Search for files by name within a workspace directory.

    Used by the search box of the workbench Files tab (the chat input's @ mention uses ``GET /files/suggest``).
    Returns file names, absolute paths, and relative paths.
    Filters out hidden files, dangerous paths, and sensitive files.
    """
    data = await run_scan(_search_workspace, workspace, q, limit)
    return success_response(data=data.model_dump())
