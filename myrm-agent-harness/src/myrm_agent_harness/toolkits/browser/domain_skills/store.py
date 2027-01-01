"""Builtin domain skill store — manifest metadata per domain.

Loads the ``manifest.json`` files shipped under ``builtin/`` once. A manifest only describes tools; the runnable
code is resolved from ``builtin.BUILTIN_DOMAIN_TOOLS``, so no manifest can add an executable.

[INPUT]
- .types::DomainSkillManifest, DomainTool (POS: manifest value objects)

[OUTPUT]
- DomainSkillStore: Read-only registry of the builtin domain skill manifests.
- get_global_domain_skill_store: Process-wide singleton accessor.

[POS]
Metadata layer of the domain skills subsystem.
"""

from __future__ import annotations

import json
import logging
from functools import cache
from pathlib import Path
from urllib.parse import urlparse

from .types import DomainSkillManifest, DomainTool

logger = logging.getLogger(__name__)

_BUILTIN_DIR = Path(__file__).parent / "builtin"


@cache
def get_global_domain_skill_store() -> DomainSkillStore:
    """Return the process-wide store; manifests are read once, on first use."""
    return DomainSkillStore()


def _domain_matches(hostname: str, pattern: str) -> bool:
    """Check if hostname matches a domain pattern (supports ``*.`` wildcard prefix)."""
    normalized = pattern.lower().strip().rstrip(".")
    if normalized.startswith("*."):
        suffix = normalized[2:]
        return hostname.endswith(f".{suffix}")
    return hostname == normalized


def _normalize_hostname(hostname: str) -> str:
    """Normalize hostname: lowercase, strip trailing dot and www. prefix."""
    h = hostname.lower().strip().rstrip(".")
    if h.startswith("www."):
        h = h[4:]
    return h


class DomainSkillStore:
    """Read-only registry of builtin domain skill manifests, loaded at construction."""

    def __init__(self) -> None:
        self._manifests: dict[str, DomainSkillManifest] = {}
        for manifest_path in sorted(_BUILTIN_DIR.glob("*/manifest.json")):
            try:
                manifest = self._parse_manifest(manifest_path)
            except (OSError, ValueError, AttributeError, TypeError):
                logger.warning("Failed to load domain skill manifest: %s", manifest_path, exc_info=True)
                continue
            self._manifests[manifest.id] = manifest
        logger.info("DomainSkillStore initialized: %d manifests loaded", len(self._manifests))

    @staticmethod
    def _parse_manifest(path: Path) -> DomainSkillManifest:
        """Parse a manifest.json into a ``DomainSkillManifest``."""
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)

        skill_id: str = raw.get("id", path.parent.name)
        python_tools = {
            tool_name: DomainTool(
                name=tool_name,
                description=tool_raw.get("description", ""),
                args=tool_raw.get("args", {}),
                returns_description=tool_raw.get("returns", ""),
            )
            for tool_name, tool_raw in raw.get("python_tools", {}).items()
        }
        return DomainSkillManifest(
            id=skill_id,
            name=raw.get("name", skill_id),
            domains=tuple(raw.get("domains", [])),
            python_tools=python_tools,
            known_traps=tuple(raw.get("known_traps", [])),
            successful_flows=tuple(raw.get("successful_flows", [])),
        )

    def match(self, url: str) -> list[DomainSkillManifest]:
        """Return all manifests whose domain patterns match *url*."""
        hostname = self._extract_hostname(url)
        if not hostname:
            return []
        return [m for m in self._manifests.values() if any(_domain_matches(hostname, d) for d in m.domains)]

    def list_skills(self) -> list[DomainSkillManifest]:
        """Return all loaded manifests."""
        return list(self._manifests.values())

    @staticmethod
    def _extract_hostname(url: str) -> str:
        try:
            parsed = urlparse(url) if "://" in url else urlparse(f"https://{url}")
        except ValueError:
            return ""
        return _normalize_hostname(parsed.hostname or "")
