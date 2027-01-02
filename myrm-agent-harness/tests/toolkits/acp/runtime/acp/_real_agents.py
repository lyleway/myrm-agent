"""A real Gemini, Qwen, Kimi Code, OpenCode or Pi, pointed at a scripted model and registered in a pool: what the real-agent ACP tests share."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.toolkits.acp.auth.launch_env import account_env
from myrm_agent_harness.toolkits.acp.drivers import DriverSpec, driver_for
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import CliSessionStore, PermissionMode, RuntimeConfig
from tests.toolkits.acp._fake_model_apis import FakeGeminiApi, FakeOpenAiChatApi, ScriptedModelApi
from tests.toolkits.acp.cli_contract import agent_binary

TURN_SECONDS = 90


def _no_files(url: str) -> dict[str, str]:
    return {}


@dataclass(frozen=True)
class ScriptedAgent:
    """How to point one agent at its scripted model.

    An agent that takes its model from the environment needs ``env`` alone. One with no form that is only environment
    reads it from files in the directory it keeps its state in: ``files`` gives their paths below that directory and
    what each holds, for the URL of the scripted model.
    """

    api: type[ScriptedModelApi]
    env: Callable[[str], dict[str, str]]
    files: Callable[[str], Mapping[str, str]] = _no_files


def _kimi_env(url: str) -> dict[str, str]:
    """Kimi takes its model from the environment once a model name is set: an OpenAI-compatible provider at ``url``."""
    return {
        "KIMI_MODEL_NAME": "fake-model",
        "KIMI_MODEL_API_KEY": "fake-key",
        "KIMI_MODEL_PROVIDER_TYPE": "openai",
        "KIMI_MODEL_BASE_URL": f"{url}/v1",
    }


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


def _pi_files(url: str) -> dict[str, str]:
    """Pi takes its model only from its agent directory: an OpenAI-compatible provider at ``url``, and the settings that pick it."""
    provider = {
        "baseUrl": f"{url}/v1",
        "api": "openai-completions",
        "apiKey": "fake-key",
        "models": [{"id": "fake-model", "input": ["text", "image"]}],
    }
    return {
        "models.json": json.dumps({"providers": {"scripted": provider}}),
        "settings.json": json.dumps({"defaultProvider": "scripted", "defaultModel": "fake-model"}),
    }


# The agents with a driver in the registry, which the admission suite holds to the real-binary suites.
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
    "kimi": ScriptedAgent(api=FakeOpenAiChatApi, env=_kimi_env),
    "opencode": ScriptedAgent(api=FakeOpenAiChatApi, env=_opencode_env),
    "pi": ScriptedAgent(api=FakeOpenAiChatApi, env=lambda _url: {}, files=_pi_files),
}


def _spec(name: str) -> DriverSpec:
    spec = driver_for(name)
    assert spec is not None, f"{name} is not a known agent"
    return spec


def default_mode(name: str) -> PermissionMode:
    """The permission mode the real-agent tests run ``name`` in unless they name another: the one its contract can hold it to.

    ``safe`` promises that the agent asks the host before it acts, which only an agent whose contract can show it asks
    is started in; any other runs as ``allow_all``.
    """
    return "allow_all" if _spec(name).acp_no_ask_proof else "safe"


def asking_agents() -> list[str]:
    """The scripted agents whose contract shows them asking: the ones the permission round trips can be run against."""
    return sorted(name for name in SCRIPTED_AGENTS if default_mode(name) == "safe")


def scripted_pool(
    name: str,
    api: ScriptedModelApi,
    home: Path,
    mode: PermissionMode | None = None,
    *,
    session_store: CliSessionStore | None = None,
    account_home: Path | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> RuntimePool:
    """A pool with the agent registered, which the pool runs over the transport its contract names.

    ``mode`` is ``default_mode(name)`` unless given. ``account_home`` runs the agent as the account whose home that is;
    ``home`` stays what the process calls its own. The files the agent reads its scripted model from are written into
    the directory it keeps its state in, which is the account's home when it runs as one. ``extra_env`` is added to the
    agent's environment.
    """
    command = agent_binary(name)
    scripted = SCRIPTED_AGENTS[name]
    env = {**scripted.env(api.base_url), "HOME": str(home), **(extra_env or {})}
    account = None if account_home is None else str(account_home)
    state_dir = _spec(name).resolve_home({**env, **account_env(command, account)})
    for relative, content in scripted.files(api.base_url).items():
        target = state_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    pool = RuntimePool(max_concurrent=1, cli_session_store=session_store)
    pool.register(
        name,
        RuntimeConfig(
            backend_type="cli",
            command=command,
            args=[],
            auth_mode="api_key",
            env=env,
            timeout_seconds=TURN_SECONDS,
            permission_mode=default_mode(name) if mode is None else mode,
            account_home=account,
        ),
    )
    return pool
