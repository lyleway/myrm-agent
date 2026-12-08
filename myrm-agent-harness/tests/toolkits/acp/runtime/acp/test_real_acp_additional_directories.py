"""The extra folders of a turn against real ACP agents: OpenCode runs a session with exactly the folders named, and the
agents that cannot take them say so.

OpenCode advertises ``sessionCapabilities.additionalDirectories``; it keeps the folders per session, lists them with it
and takes the whole new list when a session is resumed, so a folder the host stopped naming is no longer reachable.
Kimi Code advertises it too but takes folders only when it creates a session: a resumed session keeps the ones it was
created with and its list shows none, so the host hands it no folders. Gemini and Qwen do not advertise it. A turn that
names folders and gets none of them opens with a ``roots_not_attached`` notice and runs in the workspace alone; that holds
for all three. Nothing here needs a login: OpenCode opens sessions without one, and the scripted model APIs answer the others.

Run with ``-m integration``. An agent that is not installed skips its tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from acp import PROTOCOL_VERSION, spawn_agent_process
from acp.schema import Implementation

from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler, client_capabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AgentSessions
from myrm_agent_harness.toolkits.acp.status_updates import ROOTS_NOT_ATTACHED_STATUS
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig, RuntimeEventType
from tests.toolkits.acp.cli_contract import cli_binary, probe_env

from ._fakes import MemorySessionStore, run_turn
from ._real_agents import SCRIPTED_AGENTS, scripted_pool

pytestmark = pytest.mark.integration

_TIMEOUT_SECONDS = 120


def _folder(root: Path, name: str) -> str:
    path = root / name
    path.mkdir()
    return str(path)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.mark.parametrize("name", ["opencode"])
async def test_an_agent_that_keeps_folders_runs_a_session_with_exactly_the_folders_of_the_turn(
    name: str, tmp_path: Path, workspace: Path
) -> None:
    binary = cli_binary(name)
    home = tmp_path / "home"
    home.mkdir()
    first, second, third = (_folder(tmp_path, folder) for folder in ("first", "second repo", "third"))
    handler = AcpCallbackHandler(
        RuntimeConfig(backend_type="acp", command=binary), agent=binary, workspace=str(workspace)
    )

    async with asyncio.timeout(_TIMEOUT_SECONDS):
        async with spawn_agent_process(
            handler,  # type: ignore[arg-type]
            binary,
            "acp",
            env=probe_env(home),
            cwd=str(workspace),
        ) as (connection, _):
            init = await connection.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=client_capabilities(),
                client_info=Implementation(name="myrm-acp-client", version="1.0.0"),
            )
            agent = AgentCapabilities.of(init)
            sessions = AgentSessions(name, str(workspace), MemorySessionStore())

            async def listed() -> dict[str, list[str] | None]:
                response = await connection.list_sessions(cwd=str(workspace))
                return {entry.session_id: entry.additional_directories for entry in response.sessions}

            opened = await sessions.open(connection, "chat-1", agent, None, [first, second])
            kept = await sessions.open(connection, "chat-1", agent, None, [second, first])
            after_open = await listed()
            reopened = await sessions.open(connection, "chat-1", agent, None, [third])
            after_change = await listed()
            emptied = await sessions.open(connection, "chat-1", agent, None, [])
            after_removal = await listed()

    assert agent.additional_directories is True
    assert after_open[opened.agent_session_id] == [first, second]
    assert kept.agent_session_id == opened.agent_session_id
    assert (reopened.agent_session_id, reopened.notice) == (opened.agent_session_id, None)
    assert after_change[opened.agent_session_id] == [third]
    assert (emptied.agent_session_id, emptied.notice) == (opened.agent_session_id, None)
    assert not after_removal[opened.agent_session_id]


@pytest.mark.parametrize("agent", ["gemini", "qwen", "kimi"])
async def test_an_agent_that_cannot_take_folders_runs_the_turn_in_the_workspace_alone_with_a_notice(
    agent: str, workspace: Path, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    folder = _folder(tmp_path, "second repo")
    async with SCRIPTED_AGENTS[agent].api(final_text="done") as api:
        pool = scripted_pool(agent, api, home)
        try:
            text, events = await run_turn(pool, [], workspace=workspace, prompt="work", agent=agent, roots=[folder])
        finally:
            await pool.close_all()

    assert text == "done"
    (notice,) = [e for e in events if e.data.get("status") == ROOTS_NOT_ATTACHED_STATUS]
    assert notice.data["roots"] == 1
    assert events[-1].type is RuntimeEventType.DONE
    assert not any(e.type is RuntimeEventType.ERROR for e in events)
