"""A real ``codex app-server``'s threads, listed and read by the host, and continued from the list.

Same arrangement as ``test_real_codex_threads``: the model is scripted (``FakeResponsesApi``), the binary and its thread
API are real. A turn run with a session store leaves its thread in Codex's history (one without a store is ephemeral and
is never listed). The listing is Codex's own (its order, its cursor, its filters); a thread the host picks from it continues
in the folder it ran in and nowhere else. Run with ``-m integration``; a Codex that is not installed skips the tests.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts.codex_sessions import CodexSessionSource
from myrm_agent_harness.runtime.context.transcripts.sessions import SessionSourceError, SessionSourceErrorCode
from myrm_agent_harness.runtime.context.transcripts.types import CanonicalTurnRole
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord, RuntimeConfig
from tests.toolkits.acp._fake_model_apis import FakeResponsesApi, ToolCall
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.cli_contract import cli_binary
from tests.toolkits.acp.runtime.acp._fakes import continuity_notices
from tests.toolkits.acp.runtime.codex._real import codex_pool, ended_cleanly, run_turn, write_codex_home

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="the scripted shell command is POSIX"),
]

_UNKNOWN_THREAD = "00000000-0000-4000-8000-000000000000"
# Codex stamps a thread with whole seconds, so threads made closer than this share a time and have no order to list in.
_TICK_SECONDS = 1.1


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _source(env: dict[str, str]) -> CodexSessionSource:
    config = RuntimeConfig(backend_type="app_server", command=cli_binary("codex"), env=env)
    return CodexSessionSource("codex", config)


async def test_a_thread_is_listed_and_read_as_the_conversation_it_was(tmp_path: Path, workspace: Path) -> None:
    (workspace / "note.txt").write_text("hello from the note\n")
    async with FakeResponsesApi(
        calls=[ToolCall("exec_command", {"cmd": "cat note.txt"})], final_text="The note says hello."
    ) as api:
        env = write_codex_home(tmp_path, api.base_url)
        pool = codex_pool(env, store=RecordingStore())
        try:
            await run_turn(pool, workspace, prompt="read the note please")
        finally:
            await pool.close_all()

        source = _source(env)
        (listed,) = (await source.list_sessions(cwd=str(workspace))).sessions
        result = await source.read_session(listed.session_id)

    assert listed.title == "read the note please"
    assert listed.cwd is not None
    assert Path(listed.cwd).resolve() == workspace.resolve()
    assert listed.updated_at > 0
    assert result.session_id == listed.session_id
    assert result.title == "read the note please"
    assert Path(result.detected_workspace_hint or "").resolve() == workspace.resolve()
    prompt, answer = result.turns
    assert (prompt.role, prompt.content) == (CanonicalTurnRole.USER, "read the note please")
    assert (answer.role, answer.content) == (CanonicalTurnRole.ASSISTANT, "The note says hello.")
    (call,) = answer.tool_calls
    assert (call.tool_name, call.output, call.exit_code, call.is_error) == (
        "exec_command",
        "hello from the note\n",
        0,
        False,
    )
    assert "cat note.txt" in str(call.arguments["command"])


async def test_the_list_is_the_servers_own_in_its_order_with_its_cursor_and_its_folder_filter(
    tmp_path: Path, workspace: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    async with FakeResponsesApi(final_text="noted") as api:
        env = write_codex_home(tmp_path, api.base_url)
        pool = codex_pool(env, store=RecordingStore())
        try:
            for index, folder in enumerate((workspace, other, workspace)):
                await run_turn(pool, folder, prompt=f"prompt {index}", session_id=f"chat-{index}")
                await asyncio.sleep(_TICK_SECONDS)
        finally:
            await pool.close_all()

        source = _source(env)
        everything = await source.list_sessions()
        first = await source.list_sessions(limit=2)
        second = await source.list_sessions(limit=2, cursor=first.next_cursor)
        in_workspace = await source.list_sessions(cwd=str(workspace))
        by_resolved_name = await source.list_sessions(cwd=str(workspace.resolve()))

    assert [s.title for s in everything.sessions] == ["prompt 2", "prompt 1", "prompt 0"]
    assert [s.title for s in first.sessions] == ["prompt 2", "prompt 1"]
    assert [s.title for s in second.sessions] == ["prompt 0"]
    assert second.next_cursor is None
    assert [s.title for s in in_workspace.sessions] == ["prompt 2", "prompt 0"]
    assert [s.title for s in by_resolved_name.sessions] == ["prompt 2", "prompt 0"]


async def test_a_thread_that_is_not_there_and_a_cursor_that_is_not_the_servers_are_told_apart(
    tmp_path: Path, workspace: Path
) -> None:
    async with FakeResponsesApi(final_text="noted") as api:
        source = _source(write_codex_home(tmp_path, api.base_url))

        with pytest.raises(SessionSourceError) as missing:
            await source.read_session(_UNKNOWN_THREAD)
        with pytest.raises(SessionSourceError) as bad_cursor:
            await source.list_sessions(cursor="not-a-cursor")

    assert missing.value.code is SessionSourceErrorCode.NOT_FOUND
    assert bad_cursor.value.code is SessionSourceErrorCode.INVALID_CURSOR


async def test_a_listed_thread_continues_in_the_folder_it_ran_in_and_not_in_another(
    tmp_path: Path, workspace: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    async with FakeResponsesApi(final_text="noted") as api:
        env = write_codex_home(tmp_path, api.base_url)
        first = codex_pool(env, store=RecordingStore())
        try:
            await run_turn(first, workspace, prompt="my secret fruit is plum")
        finally:
            await first.close_all()
        (listed,) = (await _source(env).list_sessions(cwd=str(workspace))).sessions

        # What a host that imports the thread keeps of it: the id Codex lists and the folder it ran in.
        imported = RecordingStore()
        imported.records["imported"] = CliSessionRecord(listed.session_id, str(workspace.resolve()))
        second = codex_pool(env, store=imported)
        try:
            continued = await run_turn(second, workspace, prompt="which fruit?", session_id="imported")
        finally:
            await second.close_all()
        asked_in_continued = len(api.requests)

        moved = RecordingStore()
        moved.records["imported"] = CliSessionRecord(listed.session_id, str(workspace.resolve()))
        third = codex_pool(env, store=moved)
        try:
            relocated = await run_turn(third, elsewhere, prompt="which fruit?", session_id="imported")
        finally:
            await third.close_all()

    assert ended_cleanly(continued)
    assert continuity_notices(continued) == []
    assert "plum" in json.dumps(api.requests[asked_in_continued - 1])
    assert continuity_notices(relocated) == [ContinuityStatus.WORKSPACE_CHANGED]
    assert "plum" not in json.dumps(api.requests[-1])
