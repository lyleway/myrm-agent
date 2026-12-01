"""A stdio MCP server's secrets reach its process when the unit is built, so a changed secret has to rebuild the unit.

The execution unit is cached under the fingerprint. A stdio server receives its ``required_secrets`` in its environment
when the unit is assembled, and the pool keys its process by that environment; a unit assembled before the user changed
a secret would keep serving through the old process. The digest of the stored values of those secrets goes into the
fingerprint. It is read from the table that holds them, on the real database, so it follows every writer and not only
the ones in this process, and only the secrets a stdio server of the agent declares: an HTTP server reads its secrets as
each request goes out, and a secret no stdio server declares never reaches a process.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, update

from app.ai_agents.general_agent.agent import GeneralAgent
from app.core.types import MCPServerConfig, ModelConfig
from app.database.connection import get_session
from app.database.models import Agent, AgentSecret
from app.services.agent.backends.secret_backend import DatabaseSecretBackend
from app.services.agent.execution_cache.fingerprint import compute_execution_fingerprint
from app.services.agent.execution_cache.stdio_secrets import read_stdio_secrets_digest

_AGENT = "stdio-digest-agent"
_OTHER_AGENT = "stdio-digest-other-agent"

_STDIO_WITH_SECRETS = MCPServerConfig(name="files", type="stdio", command="npx", required_secrets=["TOKEN"])
_STDIO_WITHOUT_SECRETS = MCPServerConfig(name="files", type="stdio", command="npx")
_HTTP_WITH_SECRET_HEADER = MCPServerConfig(
    name="remote",
    type="streamable_http",
    url="https://mcp.example.com/mcp",
    headers={"Authorization": "Bearer {{secret:TOKEN}}"},
)


@pytest.fixture(autouse=True)
async def _seeded_agents() -> AsyncIterator[None]:
    async def reset() -> None:
        async with get_session() as db:
            await db.execute(delete(AgentSecret).where(AgentSecret.agent_id.in_([_AGENT, _OTHER_AGENT])))
            await db.execute(delete(Agent).where(Agent.id.in_([_AGENT, _OTHER_AGENT])))
            await db.commit()

    await reset()
    async with get_session() as db:
        db.add_all([Agent(id=_AGENT, name=_AGENT), Agent(id=_OTHER_AGENT, name=_OTHER_AGENT)])
        await db.commit()
    yield
    await reset()


@pytest.fixture
def secrets() -> DatabaseSecretBackend:
    return DatabaseSecretBackend(master_key="test-master-key")


def _wrapper(agent_id: str | None, servers: list[MCPServerConfig] | None) -> GeneralAgent:
    return GeneralAgent(
        model_cfg=ModelConfig(model="test-model", api_key="test-key", base_url="http://test"),
        mcp_config=servers,
        agent_id=agent_id,
    )


async def _digest(servers: list[MCPServerConfig] | None = None, agent_id: str | None = _AGENT) -> str:
    return await read_stdio_secrets_digest(_wrapper(agent_id, [_STDIO_WITH_SECRETS] if servers is None else servers))


class TestTheDigestFollowsTheStoredSecretsAStdioServerDeclares:
    async def test_a_secret_saved_for_the_first_time_changes_it(self, secrets: DatabaseSecretBackend) -> None:
        before = await _digest()

        await secrets.save_secret(_AGENT, "TOKEN", "v1")

        assert await _digest() != before

    async def test_a_secret_overwritten_changes_it(self, secrets: DatabaseSecretBackend) -> None:
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        await secrets.save_secret(_AGENT, "TOKEN", "v2")

        assert await _digest() != before

    async def test_a_secret_deleted_changes_it(self, secrets: DatabaseSecretBackend) -> None:
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        assert await secrets.delete_secret(_AGENT, "TOKEN")

        assert await _digest() != before

    async def test_every_secret_deleted_changes_it(self, secrets: DatabaseSecretBackend) -> None:
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        assert await secrets.delete_all_secrets(_AGENT)

        assert await _digest() != before

    async def test_a_value_changed_by_any_writer_changes_it(self, secrets: DatabaseSecretBackend) -> None:
        """The digest comes from the table, so a writer that never went through this process's backend is seen too."""
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        async with get_session() as db:
            await db.execute(
                update(AgentSecret)
                .where(AgentSecret.agent_id == _AGENT, AgentSecret.secret_key == "TOKEN")
                .values(secret_value="written-by-another-process")
            )
            await db.commit()

        assert await _digest() != before

    async def test_it_is_stable_while_nothing_is_written(self, secrets: DatabaseSecretBackend) -> None:
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        await secrets.get_secret(_AGENT, "TOKEN")
        await secrets.get_all_secrets(_AGENT)
        await secrets.list_secret_keys(_AGENT)

        assert await _digest() == before

    async def test_a_secret_no_stdio_server_declares_is_not_followed(self, secrets: DatabaseSecretBackend) -> None:
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        await secrets.save_secret(_AGENT, "UNRELATED", "v1")
        await secrets.save_secret(_AGENT, "UNRELATED", "v2")

        assert await _digest() == before

    async def test_another_agents_secret_is_not_followed(self, secrets: DatabaseSecretBackend) -> None:
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = await _digest()

        await secrets.save_secret(_OTHER_AGENT, "TOKEN", "v1")

        assert await _digest() == before


class TestThereIsNothingToFollowWithoutAStdioServerThatDeclaresSecrets:
    @pytest.mark.parametrize(
        "servers",
        [
            pytest.param([_STDIO_WITHOUT_SECRETS], id="stdio server without declared secrets"),
            pytest.param([_HTTP_WITH_SECRET_HEADER], id="http server reading secrets per request"),
            pytest.param([], id="no servers"),
        ],
    )
    async def test_the_digest_is_empty_and_no_secret_moves_it(
        self, secrets: DatabaseSecretBackend, servers: list[MCPServerConfig]
    ) -> None:
        assert await _digest(servers) == ""

        await secrets.save_secret(_AGENT, "TOKEN", "v1")

        assert await _digest(servers) == ""

    async def test_an_agent_without_mcp_servers_has_an_empty_digest(self) -> None:
        assert await read_stdio_secrets_digest(_wrapper(_AGENT, None)) == ""

    async def test_a_unit_without_an_agent_id_has_an_empty_digest(self) -> None:
        assert await _digest(agent_id=None) == ""


class TestTheFingerprintCarriesTheDigest:
    def test_a_different_digest_is_a_different_fingerprint(self) -> None:
        wrapper = _wrapper(_AGENT, [_STDIO_WITH_SECRETS])

        assert compute_execution_fingerprint(wrapper, stdio_secrets_digest="a") != compute_execution_fingerprint(
            wrapper, stdio_secrets_digest="b"
        )

    def test_the_same_digest_is_the_same_fingerprint(self) -> None:
        wrapper = _wrapper(_AGENT, [_STDIO_WITH_SECRETS])

        assert compute_execution_fingerprint(wrapper, stdio_secrets_digest="a") == compute_execution_fingerprint(
            wrapper, stdio_secrets_digest="a"
        )

    async def test_a_changed_secret_changes_the_fingerprint_of_the_agent_that_declares_it(
        self, secrets: DatabaseSecretBackend
    ) -> None:
        wrapper = _wrapper(_AGENT, [_STDIO_WITH_SECRETS])
        await secrets.save_secret(_AGENT, "TOKEN", "v1")
        before = compute_execution_fingerprint(wrapper, stdio_secrets_digest=await read_stdio_secrets_digest(wrapper))

        await secrets.save_secret(_AGENT, "TOKEN", "v2")

        after = compute_execution_fingerprint(wrapper, stdio_secrets_digest=await read_stdio_secrets_digest(wrapper))
        assert after != before
