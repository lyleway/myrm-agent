"""What the live-CLI tests share: which CLIs are installed, the prompt and the turn limit, and Codex as a host registers
it."""

from __future__ import annotations

import os
import shutil
from typing import Unpack

from myrm_agent_harness.toolkits.acp.types import RuntimeConfig
from tests.toolkits.acp._runtime_config import RuntimeConfigOverrides

SIMPLE_PROMPT = (
    "Reply ONLY with the exact text 'PONG' and nothing else. "
    "Do not add any explanation, formatting, or extra characters."
)

TIMEOUT = 120


def has_cli(name: str) -> bool:
    return shutil.which(name) is not None


HAS_CLAUDE = has_cli("claude")
HAS_CODEX = has_cli("codex")
HAS_GEMINI = has_cli("gemini")

_CODEX_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY")


def codex_config(**overrides: Unpack[RuntimeConfigOverrides]) -> RuntimeConfig:
    """Codex as a host registers it: over its app server, with an injected key when the environment has one.

    The app server reads no key from its environment, so the runtime logs the injected key in; without one the turn
    runs on the login of Codex itself.
    """
    defaults: RuntimeConfigOverrides = {
        "command": "codex",
        "permission_mode": "allow_all",
        "timeout_seconds": TIMEOUT,
        "max_turns": 1,
        "description": "Codex CLI",
    }
    credentials = {key: value for key, value in os.environ.items() if key in _CODEX_KEYS}
    if credentials:
        defaults["env"] = credentials
        defaults["auth_mode"] = "api_key"
    defaults.update(overrides)
    return RuntimeConfig(backend_type="app_server", **defaults)
