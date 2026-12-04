"""Where skills may sit inside a third-party repository, and how a requested skill name is compared.

The same rules serve the clone-side locator (a directory walk) and the tree-side scanner (GitHub's file list), so a
skill the repository browser lists is a skill the installer can find again.

[INPUT]
- backends.skills.workspace_dirs::WORKSPACE_SKILL_DIRS (POS: project skill directories of the agent hosts)

[OUTPUT]
- HOST_SKILL_DIRS: skill directories of the known agent hosts, searched in this order after ordinary paths
- MAX_SKILL_DEPTH: how many directory levels below a scan root a walk looks into
- skill_dir_rank: decide whether a directory (given as path segments) is a place skills are taken from
- may_enter_dir: decide whether a walk descends into a directory
- skill_directories: the skill directories among the file paths of a repository tree
- skill_key: normalise a skill name for comparison

[POS]
Pure path policy for the market: no I/O, so the walk and the GitHub tree scan cannot drift apart.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from myrm_agent_harness.backends.skills.workspace_dirs import WORKSPACE_SKILL_DIRS

# `.openclaw/skills` is generated from the repository's own `skills/`; it only matters inside a repository, so
# the workspace loader does not read it.
HOST_SKILL_DIRS: tuple[str, ...] = (*WORKSPACE_SKILL_DIRS, ".openclaw/skills")

# `<plugin>/skills/<category>/<name>` sits four levels below the root.
MAX_SKILL_DEPTH = 4

# Dot-directories that group skills inside a `skills/` directory (OpenAI's skills repository keeps all of its
# skills there); every other dot-directory is repository tooling.
_GROUPING_DOT_DIRS = frozenset({".curated", ".system"})
_SKIPPED_DIRS = frozenset({"node_modules", "__pycache__"})

# What marks a directory of a repository tree as a skill: the skill file in any letter case, or an agent definition.
_TREE_MARKERS = frozenset({"skill.md", "agent.yaml", "agent.yml"})

_HOST_PARTS: tuple[tuple[str, ...], ...] = tuple(tuple(path.split("/")) for path in HOST_SKILL_DIRS)
_HOST_ROOTS = frozenset(parts[:1] for parts in _HOST_PARTS)
_KEY_SEPARATORS = re.compile(r"[\W_]+")


def _host_index(parts: Sequence[str]) -> int | None:
    for index, host in enumerate(_HOST_PARTS):
        if tuple(parts[: len(host)]) == host:
            return index
    return None


def skill_dir_rank(parts: Sequence[str], *, max_depth: int | None = MAX_SKILL_DEPTH) -> int | None:
    """Rank a directory as a skill location, or ``None`` when skills are not taken from it.

    ``parts`` are the directory's segments below the repository root. Rank 0 is an ordinary path; a path inside
    ``HOST_SKILL_DIRS[i]`` ranks ``i + 1``, so sorting by rank puts ordinary paths first, then hosts in list order.
    ``max_depth`` counts levels below the root (below the host directory for a host path); ``None`` is unlimited.
    """
    host = _host_index(parts)
    skipped_from = len(_HOST_PARTS[host]) if host is not None else 0
    for index, segment in enumerate(parts[skipped_from:], start=skipped_from):
        if segment in _SKIPPED_DIRS:
            return None
        if segment.startswith(".") and not (
            segment in _GROUPING_DOT_DIRS and index > 0 and parts[index - 1] == "skills"
        ):
            return None
    if max_depth is not None and len(parts) - skipped_from > max_depth:
        return None
    return 0 if host is None else host + 1


def may_enter_dir(parts: Sequence[str]) -> bool:
    """Whether a directory walk descends into ``parts``: a skill location, or the first segment of a host directory."""
    return skill_dir_rank(parts) is not None or tuple(parts) in _HOST_ROOTS


def skill_key(name: str) -> str:
    """Normalise a skill name so ``Frontend Design``, ``frontend_design`` and ``frontend-design`` compare equal."""
    return _KEY_SEPARATORS.sub("-", name.casefold()).strip("-")


def skill_directories(paths: Iterable[str], scope: str | None = None) -> list[str]:
    """The skill directories among the file paths of a repository tree, best location first.

    ``scope`` limits the result to one directory's subtree. A skill that a host directory repeats from an ordinary
    path is listed once, at the ordinary path (mirrors are recognised by their directory name). Depth is not limited:
    the install takes the exact path.
    """
    prefix = f"{scope}/" if scope else ""
    ranks: dict[str, int] = {}
    for path in paths:
        directory, _, file_name = path.rpartition("/")
        if file_name.casefold() not in _TREE_MARKERS or (prefix and not path.startswith(prefix)):
            continue
        rank = skill_dir_rank(tuple(directory.split("/")) if directory else (), max_depth=None)
        if rank is not None:
            ranks[directory] = rank

    best: dict[str, int] = {}
    for directory, rank in ranks.items():
        key = skill_key(directory.rpartition("/")[2])
        best[key] = min(best.get(key, rank), rank)
    kept = [directory for directory, rank in ranks.items() if rank == best[skill_key(directory.rpartition("/")[2])]]
    return sorted(kept, key=lambda directory: (ranks[directory], directory))
