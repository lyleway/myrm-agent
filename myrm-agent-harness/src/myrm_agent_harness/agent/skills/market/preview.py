"""The preview of a skill before it is installed: its files, the security scan and what it declares.

[INPUT]
- backends.skills.market_protocols::SkillSearchResult (POS: skill market backend protocol: the unified interface for searching and installing external skills)
- backends.skills.scanning::ScanFinding (POS: a single finding of a skill content security scan)
- .helpers::scan_all_text_files (POS: merges the findings of every scannable file of a package into one scan result)
- .installers.base::InstalledSkillFiles (POS: the files a source delivered, with where they came from)
- agent.plugins.parser::AgentPluginParser (POS: Agent Plugins 1.0.0 package parser)
- backends.skills.prerequisites::check_skill_prerequisites (POS: skill runtime prerequisites and system dependency checking toolkit)

[OUTPUT]
- SkillPreviewResult: preview result before installation (includes the security scan)
- prebuilt_preview: preview of a prebuilt skill, which is already installed and needs no scan
- build_preview: preview of downloaded files

[POS]
Assembly of what the install dialog shows, kept apart from the market service so it can be read and tested on plain
file trees. Nothing here writes to disk or reaches the network.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from myrm_agent_harness.backends.skills.market_protocols import SkillSearchResult
from myrm_agent_harness.backends.skills.scanning import ScanFinding

from .helpers import scan_all_text_files
from .installers.base import InstalledSkillFiles

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SkillPreviewResult:
    """Preview result before installation (includes security scan)."""

    skill_id: str
    name: str
    description: str
    version: str
    files: list[str]
    scan_findings: list[ScanFinding] = field(default_factory=list)
    is_clean: bool = True
    package_type: str = "skill"
    installed_skills: list[str] = field(default_factory=list)
    declared_mcp_servers: list[str] = field(default_factory=list)
    prerequisites: dict[str, object] | None = None
    """Prerequisite status report evaluating host OS, binaries, and Python dependencies."""


def prebuilt_preview(detail: SkillSearchResult) -> SkillPreviewResult:
    """A prebuilt skill ships with the product and is already installed, so there is nothing to scan."""
    return SkillPreviewResult(
        skill_id=detail.id,
        name=detail.name,
        description=detail.description,
        version=detail.version,
        files=["SKILL.md"],
    )


def build_preview(detail: SkillSearchResult, skill_files: InstalledSkillFiles) -> SkillPreviewResult:
    """Scan the downloaded files and report what the package would install."""
    scan_result = scan_all_text_files(detail.name, skill_files.files)

    package_type = "skill"
    installed_skills: list[str] = []
    declared_mcp_servers: list[str] = []
    if "plugin.json" in skill_files.files:
        package_type = "agent_plugin"
        try:
            from myrm_agent_harness.agent.plugins.parser import AgentPluginParser

            parser = AgentPluginParser()
            parsed = parser.parse_files(skill_files.files)
            installed_skills = [s.name for s in parsed.skills]
            declared_mcp_servers = [s.name for s in parsed.servers]
        except Exception as exc:
            logger.warning("Failed to parse plugin.json during preview: %s", exc)

    return SkillPreviewResult(
        skill_id=detail.id,
        name=skill_files.name,
        description=skill_files.description,
        version=detail.version,
        files=sorted(skill_files.files.keys()),
        scan_findings=list(scan_result.findings),
        is_clean=scan_result.is_clean,
        package_type=package_type,
        installed_skills=installed_skills or [skill_files.name],
        declared_mcp_servers=declared_mcp_servers,
        prerequisites=_prerequisites_report(detail, skill_files),
    )


def _prerequisites_report(detail: SkillSearchResult, skill_files: InstalledSkillFiles) -> dict[str, object] | None:
    """What the package says it needs (manifest sections and ``requirements.json``) checked against this host."""
    try:
        from myrm_agent_harness.backends.skills.prerequisites import check_skill_prerequisites

        requirements: dict[str, object] = {}
        if isinstance(detail.extra_manifest, dict):
            for section in ("requirements", "dependencies"):
                declared = detail.extra_manifest.get(section)
                if isinstance(declared, dict):
                    requirements.update(declared)
        if "requirements.json" in skill_files.files:
            try:
                loaded = json.loads(skill_files.files["requirements.json"].decode("utf-8"))
                if isinstance(loaded, dict):
                    requirements.update(loaded)
            except Exception:
                pass  # An unreadable requirements.json is no requirement; the manifest's sections still count.

        if requirements:
            return check_skill_prerequisites(detail.id, requirements).to_dict()
    except Exception as exc:
        logger.debug("Failed to evaluate prerequisites during preview: %s", exc)
    return None
