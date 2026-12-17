"""The conversations a real Qwen or Gemini keeps over ACP: which a host may take, as what, and where they go on.

Qwen announces ``session/list`` and ``session/load``, so what it lists is listed and what it replays is the transcript;
Gemini announces no list, so it has no conversation a host may take. The model is scripted (``FakeOpenAiChatApi``,
``FakeGeminiApi``) and the agents are real: the shape of a listing, the replay of a load, the folder a conversation is
found by. Run with ``-m integration``. An agent that is not installed skips its tests, unless
``MYRM_CONTRACT_REQUIRE_CLIS`` names it. No login and no real model are involved.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts.acp_sessions import AcpSessionSource
from myrm_agent_harness.runtime.context.transcripts.session_sources import open_session_source
from myrm_agent_harness.runtime.context.transcripts.sessions import SessionSourceError, SessionSourceErrorCode
from myrm_agent_harness.runtime.context.transcripts.types import CanonicalTurnRole
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord, RuntimeConfig
from tests.toolkits.acp._brokers import AnsweringBroker
from tests.toolkits.acp._fake_model_apis import ScriptedModelApi, ToolCall
from tests.toolkits.acp.cli_contract import cli_binary

from ._fakes import MemorySessionStore, continuity_notices, run_turn
from ._real_agents import SCRIPTED_AGENTS, scripted_pool

pytestmark = pytest.mark.integration

_FRUIT = "remember: the code word is pineapple"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    (path / "note.txt").write_text("hello from the note\n")
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


def _source(agent: str, api: ScriptedModelApi, home: Path) -> AcpSessionSource:
    config = RuntimeConfig(
        backend_type="acp",
        command=cli_binary(agent),
        auth_mode="api_key",
        env={**SCRIPTED_AGENTS[agent].env(api.base_url), "HOME": str(home)},
    )
    source = open_session_source(agent, config)
    assert isinstance(source, AcpSessionSource)
    return source


async def _converse(api: ScriptedModelApi, home: Path, workspace: Path) -> MemorySessionStore:
    """Two turns of Qwen in ``workspace``: it reads the note, then answers a question about it."""
    store = MemorySessionStore()
    api.calls = [ToolCall("read_file", {"file_path": str(workspace / "note.txt")})]
    api.final_text = "the note says hello"
    pool = scripted_pool("qwen", api, home, session_store=store)
    try:
        for prompt in ("please read the note", "and what did it say?"):
            events = pool.run_turn(
                "qwen", prompt, "chat-1", workspace=str(workspace), permissions=AnsweringBroker(allowed=True)
            )
            [event async for event in events]
            api.calls = []
    finally:
        await pool.close_all()
    return store


async def test_a_session_is_listed_by_its_folder_and_read_as_the_conversation_it_was(
    workspace: Path, home: Path
) -> None:
    async with SCRIPTED_AGENTS["qwen"].api() as api:
        store = await _converse(api, home, workspace)
        source = _source("qwen", api, home)
        (listed,) = (await source.list_sessions(cwd=str(workspace))).sessions
        result = await source.read_session(listed.session_id, cwd=str(workspace))

    assert listed.session_id == store.records["chat-1"].cli_session_id
    assert listed.title == "please read the note"
    assert Path(listed.cwd or "").resolve() == workspace.resolve()
    assert listed.updated_at > 0
    assert result.title == "please read the note"
    assert [(turn.role, turn.content) for turn in result.turns] == [
        (CanonicalTurnRole.USER, "please read the note"),
        (CanonicalTurnRole.ASSISTANT, "the note says hello"),
        (CanonicalTurnRole.USER, "and what did it say?"),
        (CanonicalTurnRole.ASSISTANT, "the note says hello"),
    ]
    (call,) = result.turns[1].tool_calls
    assert (call.tool_name, call.output, call.is_error) == ("read_file", "hello from the note\n", False)
    assert call.arguments == {"file_path": str(workspace / "note.txt")}


async def test_a_session_is_found_by_the_folder_it_ran_in_and_by_no_other(
    tmp_path: Path, workspace: Path, home: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    async with SCRIPTED_AGENTS["qwen"].api() as api:
        store = await _converse(api, home, workspace)
        source = _source("qwen", api, home)
        session_id = store.records["chat-1"].cli_session_id

        elsewhere_list = await source.list_sessions(cwd=str(elsewhere))
        unscoped_list = await source.list_sessions()
        failures: dict[str, SessionSourceErrorCode] = {}
        for label, kwargs in (
            ("no folder", {}),
            ("other folder", {"cwd": str(elsewhere)}),
            ("unknown id", {"cwd": str(workspace)}),
        ):
            with pytest.raises(SessionSourceError) as failure:
                await source.read_session("no-such-session" if label == "unknown id" else session_id, **kwargs)
            failures[label] = failure.value.code

    assert elsewhere_list.sessions == ()
    # Qwen lists the conversations of the folder it is asked about; asked about none it lists the ones of its own.
    assert unscoped_list.sessions == ()
    assert source.needs_folder
    assert failures == dict.fromkeys(("no folder", "other folder", "unknown id"), SessionSourceErrorCode.NOT_FOUND)


async def test_a_listed_session_continues_in_the_folder_it_ran_in_and_not_in_another(
    tmp_path: Path, workspace: Path, home: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    async with SCRIPTED_AGENTS["qwen"].api(final_text="first reply") as api:
        first = scripted_pool("qwen", api, home, session_store=MemorySessionStore())
        try:
            await run_turn(first, [], workspace=workspace, prompt=_FRUIT, agent="qwen")
        finally:
            await first.close_all()
        (listed,) = (await _source("qwen", api, home).list_sessions(cwd=str(workspace))).sessions
        earlier_requests = len(api.requests)

        # What a host that imports the conversation keeps of it: the id the agent lists and the folder it ran in.
        imported = MemorySessionStore()
        await imported.save("imported", CliSessionRecord(listed.session_id, str(workspace.resolve())))
        second = scripted_pool("qwen", api, home, session_store=imported)
        try:
            _, continued = await run_turn(
                second, [], workspace=workspace, prompt="what is the code word?", agent="qwen", session_id="imported"
            )
        finally:
            await second.close_all()
        asked_in_continued = len(api.requests)

        moved = MemorySessionStore()
        await moved.save("imported", CliSessionRecord(listed.session_id, str(workspace.resolve())))
        third = scripted_pool("qwen", api, home, session_store=moved)
        try:
            _, relocated = await run_turn(
                third, [], workspace=elsewhere, prompt="what is the code word?", agent="qwen", session_id="imported"
            )
        finally:
            await third.close_all()

    assert continuity_notices(continued) == []
    assert any("pineapple" in json.dumps(body) for body in api.requests[earlier_requests:asked_in_continued])
    assert continuity_notices(relocated) == [ContinuityStatus.WORKSPACE_CHANGED]
    assert not any("pineapple" in json.dumps(body) for body in api.requests[asked_in_continued:])


async def test_an_agent_that_announces_no_list_has_no_conversation_to_take(workspace: Path, home: Path) -> None:
    async with SCRIPTED_AGENTS["gemini"].api() as api:
        source = _source("gemini", api, home)

        with pytest.raises(SessionSourceError) as listing:
            await source.list_sessions(cwd=str(workspace))
        with pytest.raises(SessionSourceError) as reading:
            await source.read_session("any-session", cwd=str(workspace))

    assert listing.value.code is SessionSourceErrorCode.UNSUPPORTED
    assert reading.value.code is SessionSourceErrorCode.UNSUPPORTED
