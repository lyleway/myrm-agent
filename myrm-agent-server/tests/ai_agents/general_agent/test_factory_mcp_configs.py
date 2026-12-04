"""``factory/mcp_configs.py``: the MCP configs one run connects with.

[INPUT]
- app.ai_agents.general_agent.factory.mcp_configs (POS: assembly stage that completes the session's MCP configs)

[OUTPUT]
- What ``prepare_run_mcp_configs`` hands the harness: prepared configs carrying the oversized-result vault (only with a
  workspace) and the elicitation handler, the originals left untouched, and a failed preparation that never stops a run.

[POS]
Pins the order and the conditions of the three completion steps of ``prepare_run_mcp_configs``.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai_agents.general_agent.factory.mcp_configs import prepare_run_mcp_configs
from app.core.types.business import MCPServerConfig

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent

PREPARE = "app.services.agent.mcp_runtime_prepare.prepare_mcp_configs_for_runtime"
VAULT = "app.ai_agents.general_agent.mcp_vault_handler.build_mcp_vault_handler"
ELICITATION = "app.services.agent.backends.mcp_elicitation_handler.build_mcp_elicitation_handler"
FACTORY_LOGGER = "app.ai_agents.general_agent.factory.mcp_configs"
WORKSPACE = "/workspace/chat-1"


def _server(name: str) -> MCPServerConfig:
    return MCPServerConfig(name=name, type="sse", url=f"https://{name}.example/sse")


def _wrapper(configs: list[MCPServerConfig] | None, agent_id: str | None = "agent-1") -> SimpleNamespace:
    return SimpleNamespace(agent_id=agent_id, mcp_config=configs)


class _Services:
    """Stands in for the three services a run's configs pass through; every call is recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.vault_handler = MagicMock(name="vault_handler")
        self.elicitation_handler = MagicMock(name="elicitation_handler")
        self.prepare = AsyncMock(
            side_effect=lambda _agent_id, configs: [cfg.model_copy(update={"name": f"{cfg.name}-prepared"}) for cfg in configs]
        )
        self.build_vault = MagicMock(return_value=self.vault_handler)
        self.build_elicitation = MagicMock(return_value=self.elicitation_handler)
        monkeypatch.setattr(PREPARE, self.prepare)
        monkeypatch.setattr(VAULT, self.build_vault)
        monkeypatch.setattr(ELICITATION, self.build_elicitation)


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> _Services:
    return _Services(monkeypatch)


async def _prepare(wrapper: SimpleNamespace, workspace_root: str | None = WORKSPACE) -> list[MCPServerConfig] | None:
    return await prepare_run_mcp_configs(cast("GeneralAgent", wrapper), chat_id="chat-1", workspace_root=workspace_root)


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [None, []])
async def test_a_session_without_servers_touches_no_service(services: _Services, empty: list[MCPServerConfig] | None) -> None:
    assert await _prepare(_wrapper(empty)) is empty

    services.prepare.assert_not_called()
    services.build_vault.assert_not_called()
    services.build_elicitation.assert_not_called()


@pytest.mark.asyncio
async def test_the_prepared_servers_carry_the_vault_and_the_elicitation_handler(services: _Services) -> None:
    originals = [_server("alpha"), _server("beta")]

    result = await _prepare(_wrapper(originals))

    assert result is not None
    assert [cfg.name for cfg in result] == ["alpha-prepared", "beta-prepared"]
    assert all(cfg.oversized_result_handler is services.vault_handler for cfg in result)
    assert all(cfg.elicitation_handler is services.elicitation_handler for cfg in result)
    services.prepare.assert_awaited_once_with("agent-1", originals)
    services.build_vault.assert_called_once_with(WORKSPACE)
    services.build_elicitation.assert_called_once_with(agent_id="agent-1", chat_id="chat-1")


@pytest.mark.asyncio
async def test_the_servers_the_session_holds_are_never_modified(services: _Services) -> None:
    originals = [_server("alpha")]

    await _prepare(_wrapper(originals))

    assert originals[0].name == "alpha"
    assert originals[0].oversized_result_handler is None
    assert originals[0].elicitation_handler is None


@pytest.mark.asyncio
async def test_a_session_without_a_workspace_gets_no_vault(services: _Services) -> None:
    result = await _prepare(_wrapper([_server("alpha")]), workspace_root=None)

    assert result is not None
    assert result[0].oversized_result_handler is None
    assert result[0].elicitation_handler is services.elicitation_handler
    services.build_vault.assert_not_called()


@pytest.mark.asyncio
async def test_a_session_without_an_agent_skips_preparation_and_asks_as_the_default_agent(services: _Services) -> None:
    result = await _prepare(_wrapper([_server("alpha")], agent_id=None))

    assert result is not None
    assert result[0].name == "alpha"
    services.prepare.assert_not_called()
    services.build_elicitation.assert_called_once_with(agent_id="default", chat_id="chat-1")


@pytest.mark.asyncio
async def test_a_failed_preparation_is_logged_and_the_servers_still_get_their_handlers(
    services: _Services, caplog: pytest.LogCaptureFixture
) -> None:
    services.prepare.side_effect = RuntimeError("vault unreachable")

    with caplog.at_level(logging.WARNING, logger=FACTORY_LOGGER):
        result = await _prepare(_wrapper([_server("alpha")]))

    assert result is not None
    assert [cfg.name for cfg in result] == ["alpha"]
    assert result[0].elicitation_handler is services.elicitation_handler
    assert "vault unreachable" in caplog.text


@pytest.mark.asyncio
async def test_preparation_that_leaves_no_server_builds_no_handler(services: _Services) -> None:
    services.prepare.side_effect = None
    services.prepare.return_value = []

    assert await _prepare(_wrapper([_server("alpha")])) == []

    services.build_vault.assert_not_called()
    services.build_elicitation.assert_not_called()
