"""A real ``claude``'s sessions, listed and read by the host from its project folders, and continued from the list.

The model is scripted (``ScriptedAnthropicApi``), the binary and the files it writes are real: the folder name Claude Code
gives a working directory, the shape of an entry, the id a conversation resumes by. A session the host picks from the list
continues in the folder it ran in and nowhere else. Run with ``-m integration``; without the CLI the tests skip, unless
``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts.claude_sessions import ClaudeSessionSource, project_folder
from myrm_agent_harness.runtime.context.transcripts.session_sources import open_session_source
from myrm_agent_harness.runtime.context.transcripts.types import CanonicalTurnRole
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import (
    CliSessionRecord,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._fake_anthropic import Call, Reply, Say, ScriptedAnthropicApi, tool_names, tool_results_in
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.cli_contract import cli_binary
from tests.toolkits.acp.runtime.acp._fakes import continuity_notices

pytestmark = pytest.mark.integration

_TURN_SECONDS = 90


class _Broker:
    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        return PermissionVerdict(allowed=True)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _config(api: ScriptedAnthropicApi, tmp_path: Path) -> RuntimeConfig:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    return RuntimeConfig(
        backend_type="cli",
        command=cli_binary("claude"),
        auth_mode="api_key",
        env={
            "ANTHROPIC_API_KEY": "sk-ant-api03-fake",
            "ANTHROPIC_BASE_URL": api.base_url,
            "HOME": str(home),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        },
        timeout_seconds=_TURN_SECONDS,
        max_turns=3,
    )


def _pool(config: RuntimeConfig, store: RecordingStore) -> RuntimePool:
    pool = RuntimePool(max_concurrent=1, cli_session_store=store)
    pool.register("claude", config)
    return pool


async def _turn(pool: RuntimePool, workspace: Path, prompt: str, *, chat: str = "chat-1") -> list[RuntimeEvent]:
    return [
        event async for event in pool.run_turn("claude", prompt, chat, workspace=str(workspace), permissions=_Broker())
    ]


def _last_user_text(body: Mapping[str, object]) -> str:
    """What the user wrote in the last message of a request that is theirs."""
    messages = body.get("messages")
    users = (
        [m for m in messages if isinstance(m, dict) and m.get("role") == "user"] if isinstance(messages, list) else []
    )
    content = users[-1].get("content") if users else None
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    return "".join(b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str))


def _answers(note: Path) -> Callable[[Mapping[str, object]], Reply]:
    """The model: reads the note when asked to and says it noted the rest."""

    def script(body: Mapping[str, object]) -> Reply:
        asked = "read the note" in _last_user_text(body)
        if "Read" in tool_names(body) and asked and not tool_results_in(body):
            return Reply((Say("Let me look."), Call("Read", {"file_path": str(note)})))
        return Reply((Say("Noted."),))

    return script


async def test_a_session_is_listed_and_read_as_the_conversation_it_was(tmp_path: Path, workspace: Path) -> None:
    note = workspace / "note.txt"
    note.write_text("hello from the note\n")
    async with ScriptedAnthropicApi(_answers(note)) as api:
        config = _config(api, tmp_path)
        store = RecordingStore()
        pool = _pool(config, store)
        try:
            await _turn(pool, workspace, "please read the note")
            await _turn(pool, workspace, "my secret fruit is plum")
        finally:
            await pool.close_all()

    source = open_session_source("claude", config)
    assert isinstance(source, ClaudeSessionSource)
    (listed,) = (await source.list_sessions(cwd=str(workspace))).sessions
    result = await source.read_session(listed.session_id)

    assert listed.session_id == store.records["chat-1"].cli_session_id
    assert listed.title == "please read the note"
    assert listed.cwd is not None
    assert Path(listed.cwd).resolve() == workspace.resolve()
    assert (tmp_path / "home" / ".claude" / "projects" / project_folder(listed.cwd)).is_dir()
    assert [(turn.role, turn.content) for turn in result.turns] == [
        (CanonicalTurnRole.USER, "please read the note"),
        (CanonicalTurnRole.ASSISTANT, "Let me look.\n\nNoted."),
        (CanonicalTurnRole.USER, "my secret fruit is plum"),
        (CanonicalTurnRole.ASSISTANT, "Noted."),
    ]
    (call,) = result.turns[1].tool_calls
    assert call.tool_name == "Read"
    assert call.arguments["file_path"] == str(note)
    assert "hello from the note" in (call.output or "")


async def test_a_listed_session_continues_in_the_folder_it_ran_in_and_not_in_another(
    tmp_path: Path, workspace: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    async with ScriptedAnthropicApi(_answers(workspace / "note.txt")) as api:
        config = _config(api, tmp_path)
        first = _pool(config, RecordingStore())
        try:
            await _turn(first, workspace, "my secret fruit is plum")
        finally:
            await first.close_all()
        source = open_session_source("claude", config)
        assert source is not None
        (listed,) = (await source.list_sessions(cwd=str(workspace))).sessions

        # What a host that imports the session keeps of it: the id Claude Code lists and the folder it ran in.
        imported = RecordingStore()
        imported.records["imported"] = CliSessionRecord(listed.session_id, str(workspace.resolve()))
        second = _pool(config, imported)
        try:
            continued = await _turn(second, workspace, "which fruit?", chat="imported")
        finally:
            await second.close_all()
        asked_in_continued = len(api.requests)

        moved = RecordingStore()
        moved.records["imported"] = CliSessionRecord(listed.session_id, str(workspace.resolve()))
        third = _pool(config, moved)
        try:
            relocated = await _turn(third, elsewhere, "which fruit?", chat="imported")
        finally:
            await third.close_all()

    assert continued[-1].type is RuntimeEventType.DONE
    assert continuity_notices(continued) == []
    assert "plum" in json.dumps(api.requests[asked_in_continued - 1])
    assert continuity_notices(relocated) == [ContinuityStatus.WORKSPACE_CHANGED]
    assert "plum" not in json.dumps(api.requests[-1])
