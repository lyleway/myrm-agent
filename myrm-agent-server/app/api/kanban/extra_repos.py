"""The repositories a new task spans besides its working folder, checked before the task is stored.

[INPUT]
- app.services.workspace.workspace_path_policy::resolve_workspace_path, workspace_path_http_error (POS: the one gate every workspace path passes)
- app.core.utils.errors::validation_error (POS: a 400 whose detail names the refused field and why)

[OUTPUT]
- MAX_EXTRA_REPOS: how many further repositories one task may span
- resolve_extra_repos: the canonical folders of a request's list, or a 400 naming ``extra_repos``

[POS]
A task works in its working folder (its own ``workspace_path``, else the board's default folder) and, when it spans
several repositories, in each of these as well, with write access to all of them. Each therefore passes the gate a
working folder passes and must exist already. A folder that repeats or holds another one would give the task the same
repository twice (one git worktree per folder, one branch name), so it is refused rather than guessed at.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from app.core.utils.errors import StandardHTTPException, validation_error
from app.schemas.responses import ErrorDetail
from app.services.workspace.workspace_path_policy import (
    WorkspacePathValidationError,
    resolve_workspace_path,
    workspace_path_http_error,
)

MAX_EXTRA_REPOS = 8
_FIELD = "extra_repos"


def _refusal(message: str, issue: str) -> StandardHTTPException:
    return validation_error(message, details=[ErrorDetail(field=_FIELD, issue=issue)])


def _overlap(first: str, second: str) -> bool:
    """Whether the two folders are one folder or one holds the other."""
    return first == second or Path(first) in Path(second).parents or Path(second) in Path(first).parents


def resolve_extra_repos(raw: Sequence[str], *, working_folder: str | None) -> list[str]:
    """The canonical folders of ``raw`` in the order given; raise a 400 when the task cannot span them.

    ``working_folder`` is the folder the task works in itself; a task without one has nothing the others could extend.
    """
    if not raw:
        return []
    if len(raw) > MAX_EXTRA_REPOS:
        raise _refusal(f"A task can span at most {MAX_EXTRA_REPOS} further repositories", "too_many")
    if working_folder is None:
        raise _refusal(
            "Set a working folder, or a default folder on the board, before adding further repositories",
            "needs_working_folder",
        )
    taken = [os.path.realpath(working_folder)]
    for entry in raw:
        try:
            folder = resolve_workspace_path(entry, require_directory=True)
        except WorkspacePathValidationError as exc:
            raise workspace_path_http_error(exc, field=_FIELD) from exc
        if any(_overlap(folder, other) for other in taken):
            raise _refusal(f"{folder} repeats or holds another repository of the task", "overlapping_repos")
        taken.append(folder)
    return taken[1:]
