"""Builtin manifests, the runnable tool registry, and the tool files on disk describe the same set of tools.

A manifest entry without a callable is advertised but cannot run; a callable without a manifest entry is
runnable but invisible to the agent; a tool file the registry does not import is dead code. Each mismatch is
closed here so that a new builtin tool cannot be half-registered.
"""

from __future__ import annotations

import json
from pathlib import Path

from myrm_agent_harness.toolkits.browser.domain_skills import DomainSkillStore
from myrm_agent_harness.toolkits.browser.domain_skills.builtin import BUILTIN_DOMAIN_TOOLS

_BUILTIN_DIR = Path(__file__).resolve().parents[4] / "src/myrm_agent_harness/toolkits/browser/domain_skills/builtin"


def test_manifest_tools_match_registry() -> None:
    manifest_keys = {(m.id, t) for m in DomainSkillStore().list_skills() for t in m.python_tools}
    assert manifest_keys == set(BUILTIN_DOMAIN_TOOLS)


def test_tool_files_are_exactly_the_registered_tools() -> None:
    for skill_dir in sorted(_BUILTIN_DIR.iterdir()):
        manifest_path = skill_dir / "manifest.json"
        if not manifest_path.is_file():
            continue
        skill_id: str = json.loads(manifest_path.read_text(encoding="utf-8"))["id"]
        on_disk = {path.stem for path in (skill_dir / "tools").glob("*.py")}
        registered = {tool for (sid, tool) in BUILTIN_DOMAIN_TOOLS if sid == skill_id}
        assert on_disk == registered, skill_id
