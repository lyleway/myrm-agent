"""Find the skills inside a cloned repository and choose the one a caller asked for.

A request never falls back to "whatever is nearby": a name that matches no skill, or more than one, is an error that
lists what the repository holds, so the installer cannot report success for a skill the caller did not ask for.
Nothing in a clone is trusted: a directory symlink is never entered (a repository can chain links into a walk that
never ends), and a SKILL.md symlink is read only when its real target stays inside the clone.

[INPUT]
- agent.skills.market.skill_paths::MAX_SKILL_DEPTH, may_enter_dir, skill_dir_rank, skill_key (POS: where skills may sit in a repository)
- agent.skills.market.sanitizer::SKILL_MD_FILE (POS: the canonical skill file name)
- core.security.path::is_within_boundary (POS: real-path containment of the clone)
- utils.clean_yaml::load_clean_yaml (POS: Parse step for skill frontmatter that comes from a market repository)

[OUTPUT]
- SkillLocation: a skill found in the clone
- SkillSelectionError: no skill, or no single skill, matches the request
- escapes_clone: whether a symlink leaves the clone
- find_skill_file: the skill file of one directory, in any letter case
- locate_skills: every skill of a clone
- select_skill / require_single_skill: pick the requested skill, or the only one
- parse_skill_md_metadata: name and description from a SKILL.md

[POS]
Selection policy for the git installer, kept apart from the download so it can be tested on plain directories.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.core.security.path import is_within_boundary
from myrm_agent_harness.utils.clean_yaml import load_clean_yaml

from ..sanitizer import SKILL_MD_FILE
from ..skill_paths import may_enter_dir, skill_dir_rank, skill_key

logger = logging.getLogger(__name__)

# Past this many directories a clone is not a skill repository worth walking for a name.
_MAX_SCANNED_DIRS = 50_000
# Frontmatter sits at the top of SKILL.md; the rest of a large file is never needed to learn the name.
_HEAD_BYTES = 16 * 1024
# How many skills an error message lists before it summarises the rest.
_MAX_LISTED = 20

_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SKILL_FILE_KEY = SKILL_MD_FILE.casefold()
_UNNAMED = "unnamed_skill"


class SkillSelectionError(ValueError):
    """The clone has no skill, or no single skill, for the request; the message lists the alternatives."""


@dataclass(frozen=True)
class SkillLocation:
    """One skill found in a clone."""

    directory: Path
    relative: str
    """Posix path of ``directory`` below the clone root (``""`` for the root itself)."""
    name: str
    """The name SKILL.md declares, the directory name when it declares none."""
    rank: int
    """0 for an ordinary path, ``1 + i`` inside the i-th host skill directory (see ``skill_dir_rank``)."""

    def matches(self, requested: str) -> bool:
        """Whether ``requested`` (a path or a name, any letter case) names this skill."""
        wanted = requested.strip("/")
        if self.relative and self.relative.casefold() == wanted.casefold():
            return True
        key = skill_key(wanted.rsplit("/", 1)[-1])
        if not key:
            return False
        directory_key = skill_key(self.directory.name) if self.relative else ""
        return key in (directory_key, skill_key(self.name))


def escapes_clone(item: Path | str, boundary: Path) -> bool:
    """True when a symlink's real target is outside ``boundary``; such a link is never followed."""
    if is_within_boundary(item, boundary):
        return False
    logger.warning(f"Skipping symlink that leaves the cloned repository: {item}")
    return True


def _frontmatter(content: bytes) -> dict[str, object] | None:
    match = _FRONTMATTER.match(content.decode("utf-8", errors="replace"))
    if not match:
        return None
    try:
        data = load_clean_yaml(match.group(1))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def parse_skill_md_metadata(content: bytes) -> tuple[str, str]:
    """Name and description from a SKILL.md; ``("unnamed_skill", "")`` when the frontmatter is absent or broken."""
    data = _frontmatter(content)
    if data is None:
        return _UNNAMED, ""
    return str(data.get("name", _UNNAMED)), str(data.get("description", ""))


def _declared_name(skill_file: Path) -> str | None:
    try:
        with skill_file.open("rb") as handle:
            data = _frontmatter(handle.read(_HEAD_BYTES))
    except OSError:
        return None
    if not data or data.get("name") is None:
        return None
    return str(data["name"]).strip() or None


def _scan_directory(directory: Path, boundary: Path) -> tuple[Path | None, list[Path]]:
    """One pass over a directory: its skill file (any letter case) and the real sub-directories below it."""
    skill_files: list[Path] = []
    subdirectories: list[Path] = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    if entry.name.casefold() == _SKILL_FILE_KEY:
                        if entry.is_symlink() and escapes_clone(entry.path, boundary):
                            continue
                        if entry.is_file():
                            skill_files.append(Path(entry.path))
                    elif entry.is_dir(follow_symlinks=False):
                        subdirectories.append(Path(entry.path))
                except OSError:
                    continue  # an entry that cannot be examined (a link loop) is skipped, the scan goes on
    except OSError:
        return None, []
    # SKILL.md wins over skill.md when a repository carries both.
    skill_file = min(skill_files, key=lambda path: (path.name != SKILL_MD_FILE, path.name), default=None)
    return skill_file, sorted(subdirectories)


def find_skill_file(directory: Path, boundary: Path | None = None) -> Path | None:
    """The skill file of ``directory`` in any letter case, or ``None`` (``boundary`` defaults to the directory)."""
    return _scan_directory(directory, directory if boundary is None else boundary)[0]


def locate_skills(clone_root: Path, scope: Path | None = None) -> list[SkillLocation]:
    """Every skill of the clone, ordinary paths first; ``scope`` limits the walk to one directory inside it.

    Raises:
        SkillSelectionError: the clone has more directories than a skill repository plausibly has.
    """
    start = clone_root if scope is None else scope
    pending: list[tuple[Path, tuple[str, ...]]] = [(start, Path(os.path.relpath(start, clone_root)).parts)]
    found: list[SkillLocation] = []
    visited = 0

    while pending:
        directory, parts = pending.pop()
        visited += 1
        if visited > _MAX_SCANNED_DIRS:
            raise SkillSelectionError("The repository has too many directories to search for skills")
        skill_file, subdirectories = _scan_directory(directory, clone_root)
        rank = skill_dir_rank(parts)
        if skill_file is not None and rank is not None:
            name = _declared_name(skill_file) or (directory.name if parts else _UNNAMED)
            found.append(SkillLocation(directory, "/".join(parts), name, rank))
        pending.extend((child, (*parts, child.name)) for child in subdirectories if may_enter_dir((*parts, child.name)))

    return sorted(found, key=lambda skill: (skill.rank, skill.relative))


def _without_mirrors(skills: Sequence[SkillLocation]) -> list[SkillLocation]:
    """Drop a skill whose name already appears at a better-ranked location (host directories mirror ``skills/``)."""
    best: dict[str, int] = {}
    for skill in skills:
        key = skill_key(skill.name)
        best[key] = min(best.get(key, skill.rank), skill.rank)
    return [skill for skill in skills if skill.rank == best[skill_key(skill.name)]]


def _describe(skills: Sequence[SkillLocation]) -> str:
    if not skills:
        return "The repository contains no skills."
    listed = ", ".join(f"{skill.name} ({skill.relative or '.'})" for skill in skills[:_MAX_LISTED])
    extra = len(skills) - _MAX_LISTED
    return f"Available skills: {listed}" + (f" and {extra} more" if extra > 0 else "")


def select_skill(skills: Sequence[SkillLocation], requested: str) -> SkillLocation:
    """The one skill ``requested`` names; a path or a name in any letter case, names compared by ``skill_key``.

    Of several matches the best-ranked location wins (an ordinary path over a host directory), because host
    directories repeat ``skills/``; matches that stay tied are ambiguous.

    Raises:
        SkillSelectionError: no skill matches, or several unrelated skills do.
    """
    matches = [skill for skill in skills if skill.matches(requested)]
    if not matches:
        raise SkillSelectionError(
            f"No skill named '{requested}' in this repository. {_describe(_without_mirrors(skills))}"
        )
    best_rank = min(skill.rank for skill in matches)
    chosen = [skill for skill in matches if skill.rank == best_rank]
    if len(chosen) > 1:
        paths = ", ".join(skill.relative or "." for skill in chosen[:_MAX_LISTED])
        raise SkillSelectionError(
            f"'{requested}' matches {len(chosen)} skills in this repository: {paths}. Use the full path."
        )
    return chosen[0]


def require_single_skill(skills: Sequence[SkillLocation]) -> SkillLocation:
    """The repository's only skill, for a request that names none.

    Raises:
        ValueError: the repository holds no skill.
        SkillSelectionError: it holds several, so the caller must choose.
    """
    distinct = _without_mirrors(skills)
    if len(distinct) == 1:
        return distinct[0]
    if not distinct:
        raise ValueError("SKILL.md not found in the repository")
    raise SkillSelectionError(f"Found {len(distinct)} skills; choose one. {_describe(distinct)}")
