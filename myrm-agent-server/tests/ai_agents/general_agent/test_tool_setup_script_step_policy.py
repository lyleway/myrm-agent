"""A browser script's steps get the verdict their standalone tools get for the same call, under the same profile.

The script is one tool call, which the gate judges once. Each step is judged again for the call its standalone tool
would receive, so a fill, an upload or a JavaScript evaluation that a profile refuses or asks about for the standalone
tool is refused or asked about inside the script too. Clicks and scrolls keep running in every profile.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from myrm_agent_harness.agent.security.channel_presets import build_channel_security_config
from myrm_agent_harness.agent.security.types import PermissionAction, SecurityConfig

from app.ai_agents.general_agent.tool_setup.common import _build_script_step_policy

_ALLOW = PermissionAction.ALLOW
_ASK = PermissionAction.ASK
_DENY = PermissionAction.DENY

_PROFILES: dict[str, Callable[[Path], SecurityConfig]] = {
    "readonly": lambda root: SecurityConfig.readonly(allowed_roots=(str(root),)),
    "workspace": lambda root: SecurityConfig.workspace(allowed_roots=(str(root),)),
    "web chat": lambda _root: build_channel_security_config("web_chat"),
    "web chat, local mode": lambda _root: build_channel_security_config("web_chat", local_mode=True),
}

_VERDICTS: dict[str, dict[str, PermissionAction]] = {
    "readonly": {
        "click": _ALLOW,
        "scroll": _ALLOW,
        "fill": _DENY,
        "fill_credential": _DENY,
        "upload_file": _DENY,
        "evaluate": _DENY,
    },
    "workspace": {
        "click": _ALLOW,
        "scroll": _ALLOW,
        "fill": _ASK,
        "fill_credential": _ASK,
        "upload_file": _ASK,
        "evaluate": _DENY,
    },
    "web chat": {
        "click": _ALLOW,
        "scroll": _ALLOW,
        "fill": _ASK,
        "fill_credential": _ASK,
        "upload_file": _ASK,
        "evaluate": _DENY,
    },
    "web chat, local mode": {
        "click": _ALLOW,
        "scroll": _ALLOW,
        "fill": _ALLOW,
        # Local mode relaxes the form fill, never the saved-login fill: that one stays with a person.
        "fill_credential": _ASK,
        "upload_file": _ALLOW,
        "evaluate": _DENY,
    },
}

_MATRIX = [
    pytest.param(profile, action, verdict, id=f"{profile}-{action}")
    for profile, row in _VERDICTS.items()
    for action, verdict in row.items()
]


def _call(action: str) -> tuple[str, dict[str, object]]:
    """The call a step makes: the standalone tool it stands for and the input that tool receives."""
    if action == "evaluate":
        return "browser_manage_tool", {"action": "evaluate", "value": "document.title"}
    value = "report.pdf" if action == "upload_file" else ""
    return "browser_interact_tool", {"action": action, "ref": "e1", "value": value}


@pytest.mark.parametrize(("profile", "action", "verdict"), _MATRIX)
def test_each_step_gets_the_verdict_of_its_standalone_call(
    tmp_path: Path, profile: str, action: str, verdict: PermissionAction
) -> None:
    judge = _build_script_step_policy(str(tmp_path), _PROFILES[profile](tmp_path))

    assert judge(*_call(action)) is verdict
