"""Architecture guard: the UI design expert keeps the skills and the browser its design workflow needs.

[INPUT]
- assets/prebuilt_agents/ui_design_expert.yaml
- assets/prebuilt_skills/ui-design/SKILL.md and the prebuilt skills the template binds

[OUTPUT]
- Guard tests: the template binds the design-process skill and the brand design-system skill it points to, every bound
  skill exists on disk, the browser that the skill's visual verification drives is enabled, and the tool ids are canonical

[POS]
Architecture tests protecting the wiring between the prebuilt agent template and the prebuilt skills and tools it relies on,
so renaming a skill or dropping a tool cannot silently leave the expert without the capability its prompt promises.
"""

from __future__ import annotations

import yaml
from myrm_agent_harness.api.skills import parse_skill_frontmatter

from app.services.agent.builtin_specs.builtin_tool_ids import normalize_enabled_builtin_tools
from tests.support.ui_design_skill_script import AGENT_TEMPLATE, SKILL_DOCUMENT

_SKILLS_ROOT = SKILL_DOCUMENT.parents[1]
_DESIGN_SKILLS = ("ui-design", "popular-web-designs")


def _template_list(key: str) -> list[str]:
    return list(yaml.safe_load(AGENT_TEMPLATE.read_text(encoding="utf-8"))[key])


def test_the_design_process_skill_and_the_brand_systems_it_points_to_are_bound() -> None:
    bound = _template_list("prebuilt_skill_ids")
    missing = [skill_id for skill_id in _DESIGN_SKILLS if skill_id not in bound]
    assert not missing, f"ui_design_expert.yaml lost its binding to {missing}; current bindings: {bound}"


def test_every_bound_skill_exists_on_disk() -> None:
    for skill_id in _template_list("prebuilt_skill_ids"):
        assert (_SKILLS_ROOT / skill_id / "SKILL.md").is_file(), (
            f"prebuilt_skill_ids references a skill that does not exist: {skill_id}"
        )


def test_the_browser_the_visual_verification_drives_is_enabled() -> None:
    allowed = (
        parse_skill_frontmatter(SKILL_DOCUMENT.read_text(encoding="utf-8"), SKILL_DOCUMENT.parent.name).allowed_tools or ""
    ).split()
    if "browser_navigate_tool" in allowed:
        assert "browser" in _template_list("enabled_builtin_tools"), (
            "ui-design verifies its page in a browser, so the expert has to enable the browser tool"
        )


def test_enabled_builtin_tools_are_canonical_ids() -> None:
    tools = _template_list("enabled_builtin_tools")
    assert normalize_enabled_builtin_tools(tools) == tools
