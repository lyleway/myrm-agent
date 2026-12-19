"""A prebuilt skill asks, when it is enabled, for every permission its allowed tools are checked against.

A skill that is loaded may use a tool only for a permission the user granted it, and the user is asked for a permission
when enabling the skill only if the skill's SKILL.md declares it. A permission left undeclared is never asked for, so the
guardrail refuses the tool the first time the loaded skill calls it.

[INPUT]
- assets/prebuilt_skills/<skill>/SKILL.md: the frontmatter the seed sync reads
- myrm_agent_harness tool registry: the permission each allowed tool is checked against

[OUTPUT]
- Fails when a tool in ``allowed-tools`` is checked against a permission that ``required_permissions`` does not name.

[POS]
Static contract of the prebuilt skills listed in ``_DECLARING_SKILLS``, next to the script tests; it keeps the enable
prompt and the runtime guardrail agreeing without a model or a server. A skill joins the list once its SKILL.md declares
its permissions.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from myrm_agent_harness.api.skills import parse_skill_frontmatter
from myrm_agent_harness.backends.skills.permission_validator import map_permission_to_skill_permission
from myrm_agent_harness.core.security.tool_registry.registry import resolve_permission_type

_DECLARING_SKILLS = ("imap-smtp-email", "blog-monitoring")
_SKILLS_DIR = Path(__file__).resolve().parents[2] / "assets" / "prebuilt_skills"


@pytest.mark.parametrize("skill_id", _DECLARING_SKILLS)
def test_every_tool_the_skill_allows_has_its_permission_declared(skill_id: str) -> None:
    frontmatter = parse_skill_frontmatter((_SKILLS_DIR / skill_id / "SKILL.md").read_text(encoding="utf-8"), skill_id)
    allowed_tools = (frontmatter.allowed_tools or "").split()
    assert allowed_tools, "the skill declares no allowed-tools, so there is nothing to compare"

    needed = {
        permission
        for tool in allowed_tools
        if (permission := map_permission_to_skill_permission(resolve_permission_type(tool, {}))) is not None
    }

    missing = sorted(permission.value for permission in needed if permission not in frontmatter.required_permissions)
    assert not missing, f"enabling the skill never asks for {missing}, so the guardrail refuses what its allowed-tools run"
