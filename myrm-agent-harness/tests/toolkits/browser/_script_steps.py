"""Step policy for tests that check what a script does, not which of its steps a permission lets run."""

from __future__ import annotations

from myrm_agent_harness.core.security.types import PermissionAction


def allow_every_step(_tool_name: str, _tool_input: dict[str, object]) -> PermissionAction:
    return PermissionAction.ALLOW
