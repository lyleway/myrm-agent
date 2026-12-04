"""Curated third-party skills the Discover tab recommends.

[INPUT]
- assets/recommended_skills.yaml (POS: the curated, commit-pinned manifest)
- myrm_agent_harness.agent.skills.market.sanitizer::SKILL_NAME_PATTERN (POS: the skill name rule an install enforces)
- myrm_agent_harness.backends.skills.market_protocols::SkillSearchResult (POS: what the install flow consumes)
- app.services.agent.template_utils::resolve_i18n (POS: Accept-Language text pick shared with agent templates)

[OUTPUT]
- RECOMMENDED_SOURCE: the source name recommended skills install under
- RecommendedSkill: one validated manifest entry
- load_recommended_skills(): the validated manifest, read once
- RecommendedSkillSource: the manifest as a market SkillSource

[POS]
An entry names one folder of one GitHub repository at one commit, so an install fetches exactly the files that were
reviewed. It installs through the ordinary market flow (preview, security scan, quarantine, provenance), and nothing in
the agent templates or default skill sets refers to it: every recommendation is opt-in.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Final, Self

import yaml
from myrm_agent_harness.agent.skills.market.sanitizer import SKILL_MD_FILE, SKILL_NAME_PATTERN
from myrm_agent_harness.backends.skills.market_protocols import SkillSearchResult
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.services.agent.template_utils import resolve_i18n

logger = logging.getLogger(__name__)

RECOMMENDED_SOURCE: Final = "recommended"
MANIFEST_PATH: Final = Path(__file__).resolve().parents[4] / "assets" / "recommended_skills.yaml"

_REPOSITORY = re.compile(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_LICENSE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*")
_SUMMARY_LANGUAGES: Final = frozenset({"zh", "en"})
_MAX_SUMMARY_CHARS: Final = 160


def _relative_posix(value: str) -> str:
    """A path inside a repository or a skill folder: relative, forward slashes, no empty or dot segments."""
    segments = value.split("/")
    if not value or "\\" in value or any(segment in {"", ".", ".."} for segment in segments):
        raise ValueError(f"Expected a relative path with forward slashes and no '.' or '..' segments, got {value!r}")
    return value


class RecommendedSkill(BaseModel):
    """One recommended skill: where it lives, which commit was reviewed, and how to describe it to a user."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    name: str
    """The skill name its SKILL.md declares; also the install directory and the id of the recommendation."""
    author: str
    license: str
    """SPDX identifier the publisher states in the repository."""
    repository: str
    path: str
    """The skill folder inside the repository."""
    commit: str
    """The full SHA that was installed and scanned; an install fetches exactly this commit."""
    summary: Mapping[str, str]
    """One line per language (``zh`` and ``en``) shown on the recommendation card."""
    exclude: tuple[str, ...] = ()
    """Paths of the skill folder left out of the install, for files the skill does not need at run time."""

    @field_validator("name")
    @classmethod
    def _name_is_a_skill_name(cls, value: str) -> str:
        if not SKILL_NAME_PATTERN.fullmatch(value):
            raise ValueError(f"Not a valid skill name: {value!r}")
        return value

    @field_validator("author")
    @classmethod
    def _author_is_present(cls, value: str) -> str:
        if not value:
            raise ValueError("The author must not be empty")
        return value

    @field_validator("license")
    @classmethod
    def _license_is_an_spdx_identifier(cls, value: str) -> str:
        if not _LICENSE.fullmatch(value):
            raise ValueError(f"Expected an SPDX license identifier such as 'MIT', got {value!r}")
        return value

    @field_validator("repository")
    @classmethod
    def _repository_is_a_github_repository(cls, value: str) -> str:
        if not _REPOSITORY.fullmatch(value):
            raise ValueError(f"Expected https://github.com/<owner>/<repo> without a suffix, got {value!r}")
        return value

    @field_validator("path")
    @classmethod
    def _path_is_relative(cls, value: str) -> str:
        return _relative_posix(value)

    @field_validator("commit")
    @classmethod
    def _commit_is_a_full_sha(cls, value: str) -> str:
        if not _COMMIT.fullmatch(value):
            raise ValueError("A recommendation is pinned to a full, lower-case 40-character commit SHA")
        return value

    @field_validator("summary")
    @classmethod
    def _summary_is_one_line_per_language(cls, value: Mapping[str, str]) -> Mapping[str, str]:
        if set(value) != _SUMMARY_LANGUAGES:
            raise ValueError("The summary needs exactly the languages 'zh' and 'en'")
        for language, text in value.items():
            if not text.strip() or "\n" in text or len(text) > _MAX_SUMMARY_CHARS:
                raise ValueError(
                    f"The {language!r} summary must be one non-empty line of at most {_MAX_SUMMARY_CHARS} characters"
                )
        return value

    @field_validator("exclude")
    @classmethod
    def _exclude_keeps_the_skill_file(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for entry in value:
            if _relative_posix(entry).casefold() == SKILL_MD_FILE.casefold():
                raise ValueError("The skill file cannot be excluded")
        return value

    def to_result(self, accept_language: str | None = None) -> SkillSearchResult:
        """The install contract of this entry; the summary follows ``Accept-Language`` (English by default)."""
        return SkillSearchResult(
            id=self.name,
            name=self.name,
            description=resolve_i18n(dict(self.summary), accept_language),
            source=RECOMMENDED_SOURCE,
            author=self.author,
            install_url=self.repository,
            install_method="git",
            readme_url=self.repository,
            subdirectory=self.path,
            ref=self.commit,
            exclude=self.exclude,
            license=self.license,
        )


class _Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    skills: tuple[RecommendedSkill, ...]

    @model_validator(mode="after")
    def _names_are_unique(self) -> Self:
        names = [skill.name.casefold() for skill in self.skills]
        if len(names) != len(set(names)):
            raise ValueError("Recommended skill names must be unique")
        return self


@lru_cache(maxsize=1)
def load_recommended_skills(path: Path = MANIFEST_PATH) -> tuple[RecommendedSkill, ...]:
    """Read and validate the manifest once.

    Raises:
        ValueError: the file is not valid YAML or an entry breaks a rule (pydantic's error names the entry and field).
    """
    return _Manifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).skills


class RecommendedSkillSource:
    """The manifest as a market ``SkillSource``, so a recommendation installs through the ordinary market flow.

    A build that does not ship the manifest has an empty shelf instead of a failing Discover tab, as the other
    asset loaders (prebuilt skills, agent templates) behave; a manifest that exists but breaks a rule still raises.
    """

    def __init__(self, skills: Sequence[RecommendedSkill] | None = None, manifest: Path = MANIFEST_PATH) -> None:
        self._skills = skills
        self._manifest = manifest

    @property
    def source_name(self) -> str:
        return RECOMMENDED_SOURCE

    async def search(self, query: str, limit: int = 10) -> list[SkillSearchResult]:
        # The shelf is the only place these appear. Ranking a pinned entry against open results would also let an
        # unpinned look-alike of the same name win the market's de-duplication.
        return []

    async def get_detail(self, skill_id: str) -> SkillSearchResult | None:
        wanted = skill_id.casefold()
        return next((s.to_result() for s in await self._entries() if s.name.casefold() == wanted), None)

    async def results(self, accept_language: str | None = None) -> list[SkillSearchResult]:
        """Every recommendation, in manifest order, described in the caller's language."""
        return [skill.to_result(accept_language) for skill in await self._entries()]

    async def _entries(self) -> Sequence[RecommendedSkill]:
        if self._skills is None:
            try:
                # Off the event loop: the first call reads the manifest from disk.
                self._skills = await asyncio.to_thread(load_recommended_skills, self._manifest)
            except FileNotFoundError:
                logger.warning("Recommended skills manifest not found: %s; the shelf stays empty", self._manifest)
                self._skills = ()
        return self._skills
