"""A real Gemini, Qwen or OpenCode, pointed at a scripted model and registered in a pool: what the real-agent ACP tests share."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import CliSessionStore, PermissionMode, RuntimeConfig
from tests.toolkits.acp._fake_model_apis import FakeGeminiApi, FakeOpenAiChatApi, ScriptedModelApi
from tests.toolkits.acp.cli_contract import cli_binary

TURN_SECONDS = 90


@dataclass(frozen=True)
class ScriptedAgent:
    """How to point one agent at its scripted model."""

    api: type[ScriptedModelApi]
    env: Callable[[str], dict[str, str]]


def _opencode_env(url: str) -> dict[str, str]:
    """OpenCode takes its model from an inline config: a provider of the OpenAI-compatible kind, which the binary carries."""
    provider = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Scripted",
        "options": {"baseURL": f"{url}/v1", "apiKey": "fake-key"},
        "models": {"fake-model": {"name": "fake-model", "limit": {"context": 128_000, "output": 8_192}}},
    }
    config = {
        "provider": {"scripted": provider},
        "model": "scripted/fake-model",
        "autoupdate": False,
        "share": "disabled",
    }
    return {"OPENCODE_CONFIG_CONTENT": json.dumps(config)}


# The agents with a driver of their own, which the admission suite holds to the real-binary suites.
SCRIPTED_AGENTS = {
    "gemini": ScriptedAgent(
        api=FakeGeminiApi,
        env=lambda url: {
            "GEMINI_API_KEY": "fake-key",
            "GOOGLE_GEMINI_BASE_URL": url,
            "GEMINI_MODEL": "gemini-2.5-flash",
        },
    ),
    "qwen": ScriptedAgent(
        api=FakeOpenAiChatApi,
        env=lambda url: {"OPENAI_API_KEY": "fake-key", "OPENAI_BASE_URL": f"{url}/v1", "OPENAI_MODEL": "fake-model"},
    ),
}

# An ACP agent the host runs by its command, with no driver: the suites that name it say so. It declares no mode in which it
# asks the host, so it runs allowed.
OPENCODE = "opencode"
_SCRIPTED_BY_COMMAND = {OPENCODE: ScriptedAgent(api=FakeOpenAiChatApi, env=_opencode_env)}


def scripted_agent(name: str) -> ScriptedAgent:
    """How ``name``, an agent with a driver or OpenCode, is pointed at its scripted model."""
    return SCRIPTED_AGENTS[name] if name in SCRIPTED_AGENTS else _SCRIPTED_BY_COMMAND[name]


def scripted_pool(
    name: str,
    api: ScriptedModelApi,
    home: Path,
    mode: PermissionMode = "safe",
    *,
    session_store: CliSessionStore | None = None,
    account_home: Path | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> RuntimePool:
    """A pool with the agent registered, which the pool runs over the transport its contract names.

    An agent with a driver is registered with the type ``cli``; OpenCode, with the type ``acp`` and its ``acp`` argument.
    ``account_home`` runs it as the account whose home that is; ``home`` stays what the process calls its own.
    ``extra_env`` is added to the agent's environment.
    """
    by_command = name in _SCRIPTED_BY_COMMAND
    pool = RuntimePool(max_concurrent=1, cli_session_store=session_store)
    pool.register(
        name,
        RuntimeConfig(
            backend_type="acp" if by_command else "cli",
            command=cli_binary(name),
            args=["acp"] if by_command else [],
            auth_mode="api_key",
            env={**scripted_agent(name).env(api.base_url), "HOME": str(home), **(extra_env or {})},
            timeout_seconds=TURN_SECONDS,
            permission_mode="allow_all" if by_command else mode,
            account_home=None if account_home is None else str(account_home),
        ),
    )
    return pool
