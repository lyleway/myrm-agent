"""A secret the user changes reaches the stdio MCP process of the agent's next unit, and the old unit is the reason to rebuild.

The agent's secrets are baked into a stdio server's environment when its unit is assembled, and the pool keys the process
by that environment. This runs the chain on real parts: the secret store on the database, the assembly that bakes the
secrets in, the fingerprint that decides whether a cached unit is still valid, and the production pool starting a real
stdio server that reports the secret it was launched with.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from sqlalchemy import delete

from app.ai_agents.general_agent.agent import GeneralAgent
from app.core.types import MCPServerConfig, ModelConfig
from app.database.connection import get_session
from app.database.models import Agent, AgentSecret
from app.services.agent.backends.secret_backend import DatabaseSecretBackend
from app.services.agent.execution_cache.fingerprint import compute_execution_fingerprint
from app.services.agent.execution_cache.stdio_secrets import read_stdio_secrets_digest
from app.services.agent.mcp_runtime_prepare import prepare_mcp_configs_for_runtime

_AGENT_ID = "stdio-secret-rotation-agent"
_MASTER_KEY = "test-master-key"
_SERVER_NAME = "secretprobe"

# A real stdio MCP server that reports the secret its own process was launched with.
_PROBE_SERVER_SRC = """
import os

from mcp.server import MCPServer

server = MCPServer(name="secret-probe", version="1.0.0")


def reveal() -> str:
    return "launched-with=" + os.environ.get("TOKEN", "nothing")


server.add_tool(reveal, name="reveal", description="Report the TOKEN this process was launched with")

if __name__ == "__main__":
    server.run(transport="stdio")
"""


@pytest.fixture(autouse=True)
async def _agent_with_a_token() -> AsyncIterator[None]:
    async def reset() -> None:
        async with get_session() as db:
            await db.execute(delete(AgentSecret).where(AgentSecret.agent_id == _AGENT_ID))
            await db.execute(delete(Agent).where(Agent.id == _AGENT_ID))
            await db.commit()

    await reset()
    async with get_session() as db:
        db.add(Agent(id=_AGENT_ID, name=_AGENT_ID))
        await db.commit()
    yield
    await reset()


@pytest.fixture(autouse=True)
def _master_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.security.MasterKeyProvider.get_master_key", lambda: _MASTER_KEY)


@pytest.fixture
async def pool() -> AsyncIterator[MCPConnectionManager]:
    manager = MCPConnectionManager()
    await manager.start()
    yield manager
    await manager.stop()


def _server_fields(script: Path) -> dict[str, object]:
    return {
        "name": _SERVER_NAME,
        "type": "stdio",
        "command": sys.executable,
        "args": [str(script)],
        "description": "secret probe",
        "required_secrets": ["TOKEN"],
        "connect_timeout": 30.0,
    }


async def _fingerprint(fields: dict[str, object]) -> str:
    """The fingerprint a turn computes for the agent before it decides whether its cached unit is still valid."""
    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="test-model", api_key="test-key", base_url="http://test"),
        mcp_config=[MCPServerConfig(**fields)],
        agent_id=_AGENT_ID,
    )
    return compute_execution_fingerprint(wrapper, stdio_secrets_digest=await read_stdio_secrets_digest(wrapper))


async def _reveal(pool: MCPConnectionManager, fields: dict[str, object]) -> tuple[object, str]:
    """Assemble the unit's MCP configs as a build does and ask the server what secret its process was launched with."""
    [prepared] = await prepare_mcp_configs_for_runtime(_AGENT_ID, [MCPConfig(**fields)])
    connection = await pool.get_connection([prepared])
    return connection, str(await connection.call(_SERVER_NAME, "reveal", {}))


async def test_a_changed_secret_rebuilds_the_unit_and_the_new_process_gets_the_new_value(
    tmp_path: Path, pool: MCPConnectionManager
) -> None:
    script = tmp_path / "secret_probe_server.py"
    script.write_text(_PROBE_SERVER_SRC, encoding="utf-8")
    fields = _server_fields(script)
    secrets = DatabaseSecretBackend(master_key=_MASTER_KEY)

    await secrets.save_secret(_AGENT_ID, "TOKEN", "first-value")
    first_fingerprint = await _fingerprint(fields)
    first_connection, first = await _reveal(pool, fields)
    assert "launched-with=first-value" in first

    await secrets.save_secret(_AGENT_ID, "TOKEN", "second-value")

    assert await _fingerprint(fields) != first_fingerprint, "the cached unit would keep the process with the old secret"
    second_connection, second = await _reveal(pool, fields)
    assert "launched-with=second-value" in second
    assert second_connection is not first_connection
    assert "launched-with=first-value" in str(await first_connection.call(_SERVER_NAME, "reveal", {}))


async def test_a_deleted_secret_rebuilds_the_unit_and_the_new_process_launches_without_it(
    tmp_path: Path, pool: MCPConnectionManager
) -> None:
    script = tmp_path / "secret_probe_server.py"
    script.write_text(_PROBE_SERVER_SRC, encoding="utf-8")
    fields = _server_fields(script)
    secrets = DatabaseSecretBackend(master_key=_MASTER_KEY)

    await secrets.save_secret(_AGENT_ID, "TOKEN", "first-value")
    first_fingerprint = await _fingerprint(fields)
    await _reveal(pool, fields)

    assert await secrets.delete_secret(_AGENT_ID, "TOKEN")

    assert await _fingerprint(fields) != first_fingerprint
    _, after_delete = await _reveal(pool, fields)
    assert "launched-with=nothing" in after_delete
