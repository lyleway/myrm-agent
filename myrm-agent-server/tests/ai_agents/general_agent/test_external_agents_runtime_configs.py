"""The runtime config of each external agent without a pool: the agents it covers and that it is the one a pool registers.

[POS]
Tests for ``runtime_configs`` in app/ai_agents/general_agent/external_agents_runtime_config.py (and ``agent_runtime_configs``
in external_agents.py): what reads an agent's saved sessions gets the agent as it is run (its command, account, mode) for
exactly the agents a pool would register, and no MCP server is mounted for it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

from app.ai_agents.general_agent.external_agents import agent_runtime_configs
from app.ai_agents.general_agent.external_agents_runtime_config import (
    _config_fingerprint,
    _register_backends_on_pool,
    runtime_configs,
)
from app.config.deploy_mode import get_deploy_mode
from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing


def _use_deploy_mode(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("DEPLOY_MODE", mode)
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


@pytest.fixture(autouse=True)
def _local_deployment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("MYRM_DATA_DIR", str(tmp_path / "data"))
    _use_deploy_mode(monkeypatch, "local")
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


def _registered(configs: list[dict[str, object]], *, memory_agent_id: str | None = None) -> dict[str, RuntimeConfig]:
    pool = MagicMock()
    _register_backends_on_pool(pool, configs, memory_agent_id=memory_agent_id)
    return {call.args[0]: call.args[1] for call in pool.register.call_args_list}


def _agent(name: str, command: str | None = None, **extra: object) -> dict[str, object]:
    return {"name": name, "command": command or name, **extra}


class TestWhichAgentsHaveAConfig:
    def test_every_usable_agent_has_one_under_its_name(self) -> None:
        configs = runtime_configs([_agent("claude"), _agent("work-codex", "codex")])

        assert set(configs) == {"claude", "work-codex"}
        assert configs["work-codex"].command == "codex"

    @pytest.mark.parametrize(
        "entry",
        [
            _agent("off", enabled=False),
            {"name": "no-command"},
            {"command": "claude"},
            _agent("odd", "some-agent", type="no-such-backend"),
            _agent("bad-account", account="../escape"),
        ],
    )
    def test_an_entry_that_cannot_run_has_none(self, entry: dict[str, object]) -> None:
        assert runtime_configs([entry, _agent("claude")]).keys() == {"claude"}

    def test_an_agent_this_deployment_does_not_run_has_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _use_deploy_mode(monkeypatch, "sandbox")

        assert runtime_configs([_agent("claude"), _agent("gemini")]).keys() == {"gemini"}

    def test_no_entries_make_no_configs(self) -> None:
        assert runtime_configs([]) == {}


class TestItIsTheConfigAPoolRegisters:
    def test_each_agent_has_the_config_the_pool_is_given(self) -> None:
        entries = [
            _agent("claude", permissionMode="allow_all", timeout=120, maxTurns=7),
            _agent("codex", env={"A": "1"}, args=["--flag"]),
            _agent("gemini", authMode="api_key", description="reviewer"),
            _agent("off", enabled=False),
        ]

        assert runtime_configs(entries) == _registered(entries)

    def test_the_account_an_agent_runs_as_is_part_of_it(self) -> None:
        configs = runtime_configs([_agent("claude", account="work"), _agent("codex")])

        assert configs["claude"].account_home is not None and configs["claude"].account_home.endswith("work")
        assert configs["codex"].account_home is None

    def test_a_missing_permission_mode_fails_closed(self) -> None:
        assert runtime_configs([_agent("claude")])["claude"].permission_mode == "safe"

    def test_no_memory_server_is_mounted_even_for_an_agent_that_shares_memory(self) -> None:
        entries = [_agent("gemini", shareMemory=True)]

        assert _registered(entries, memory_agent_id="agent-7")["gemini"].mcp_servers != ()
        assert runtime_configs(entries)["gemini"].mcp_servers == ()


class TestTheModeACustomAcpAgentAsksIn:
    """``askMode`` is what lets a custom ACP agent run in ``safe``; no other agent has one."""

    @pytest.mark.parametrize(("stored", "expected"), [("ask", "ask"), ("  plan ", "plan"), ("", None), ("  ", None), (3, None)])
    def test_a_custom_acp_agent_gets_the_mode_as_a_trimmed_name(self, stored: object, expected: str | None) -> None:
        configs = runtime_configs([_agent("mine", "my-acp-agent", type="acp", askMode=stored)])

        assert configs["mine"].ask_mode == expected

    @pytest.mark.parametrize(
        ("command", "type_"),
        [
            # A known agent's mode is its contract's, a CLI or app-server agent has none.
            ("gemini", "acp"),
            ("/usr/local/bin/qwen", "cli"),
            ("my-cli-agent", "cli"),
            ("my-app-server-agent", "app_server"),
        ],
    )
    def test_no_other_agent_is_given_one(self, command: str, type_: str) -> None:
        configs = runtime_configs([_agent("a", command, type=type_, askMode="ask")])

        assert configs["a"].ask_mode is None

    def test_the_pool_is_rebuilt_when_the_mode_changes_and_not_when_it_would_be_ignored(self) -> None:
        custom = _agent("mine", "my-acp-agent", type="acp")
        known = _agent("gemini")

        assert _config_fingerprint([custom]) != _config_fingerprint([{**custom, "askMode": "ask"}])
        assert _config_fingerprint([known]) == _config_fingerprint([{**known, "askMode": "ask"}])


def test_the_server_facade_gives_the_same_configs() -> None:
    entries = [_agent("claude"), _agent("codex", account="work")]

    assert agent_runtime_configs(entries) == runtime_configs(entries)
