"""run_site_tool permission: only builtin domain tools that write files need file_write; reads stay browser_manage."""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.tool_registry import resolve_permission_type


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('bilibili:export_data:{"data": "[]"}', "file_write"),
        ("bilibili:export_data", "file_write"),
        (" bilibili : export_data ", "file_write"),
        ('x-com:get_timeline_posts:{"max_posts": 5}', "browser_manage"),
        ("bilibili:get_video_feed", "browser_manage"),
        ("unknown:export_data", "browser_manage"),
        ("", "browser_manage"),
    ],
)
def test_run_site_tool_permission(value: str, expected: str) -> None:
    assert resolve_permission_type("browser_manage_tool", {"action": "run_site_tool", "value": value}) == expected
