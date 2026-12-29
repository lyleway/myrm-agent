"""run_site_tool permission: a builtin domain tool that writes files needs file_write; reads stay browser_manage."""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.tool_registry import resolve_permission_type
from myrm_agent_harness.core.security.tool_registry.registry import _DOMAIN_TOOL_PERMISSIONS
from myrm_agent_harness.toolkits.browser.domain_skills.builtin import BUILTIN_DOMAIN_TOOLS


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('bilibili:export_data:{"data": "[]"}', "file_write"),
        ("bilibili:export_data", "file_write"),
        (" bilibili : export_data ", "file_write"),
        ('x-com:get_timeline_posts:{"max_posts": 5}', "browser_manage"),
        ("bilibili:get_video_feed", "browser_manage"),
        ("unknown:export_data", "file_write"),
        ("", "file_write"),
    ],
)
def test_run_site_tool_permission(value: str, expected: str) -> None:
    assert resolve_permission_type("browser_manage_tool", {"action": "run_site_tool", "value": value}) == expected


def test_every_runnable_domain_tool_has_an_explicit_permission() -> None:
    assert set(_DOMAIN_TOOL_PERMISSIONS) == {f"{skill_id}:{tool}" for skill_id, tool in BUILTIN_DOMAIN_TOOLS}
