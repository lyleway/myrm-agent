"""A real ``claude`` is given the earlier messages of a chat when its session starts over, and nothing when it continues.

The model is scripted (``ScriptedAnthropicApi``) and keeps every request it gets; the binary is real, so what the tests read
is what Claude Code built from the prompt the host sent: the record in front of the prompt, the prompt last and whole.
Run with ``-m integration``; without the CLI the tests skip, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import HISTORY_RELAYED_STATUS, BriefTurn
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
from tests.toolkits.acp._fake_anthropic import Reply, Say, ScriptedAnthropicApi
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.cli_contract import cli_binary
from tests.toolkits.acp.runtime.acp._fakes import continuity_notices

pytestmark = pytest.mark.integration

_TURN_SECONDS = 90
_EARLIER = (BriefTurn("user", "my secret fruit is plum"), BriefTurn("assistant", "Noted, plum it is."))
_PROMPT = "which fruit did I name?"


class _Broker:
    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        return PermissionVerdict(allowed=True)


class _Earlier:
    """A history provider that counts how often the runtime asked it."""

    def __init__(self) -> None:
        self.asked = 0

    def __call__(self) -> Sequence[BriefTurn]:
        self.asked += 1
        return _EARLIER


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


async def _turn(
    pool: RuntimePool, workspace: Path, earlier: _Earlier | None, *, chat: str = "chat-1"
) -> list[RuntimeEvent]:
    return [
        event
        async for event in pool.run_turn(
            "claude", _PROMPT, chat, workspace=str(workspace), permissions=_Broker(), history=earlier
        )
    ]


def _user_texts(body: Mapping[str, object]) -> list[str]:
    """The text blocks of the last user message of a request: what the person, and the host for them, wrote."""
    messages = body.get("messages")
    users = (
        [m for m in messages if isinstance(m, dict) and m.get("role") == "user"] if isinstance(messages, list) else []
    )
    content = users[-1].get("content") if users else None
    if isinstance(content, str):
        return [content]
    blocks = content if isinstance(content, list) else []
    return [b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str)]


def _relayed(events: list[RuntimeEvent]) -> list[int]:
    """How many earlier messages each ``history_relayed`` notice of a turn says the agent was given."""
    counts: list[int] = []
    for event in events:
        if event.type is RuntimeEventType.STATUS_UPDATE and event.data.get("status") == HISTORY_RELAYED_STATUS:
            turns = event.data["turns"]
            assert isinstance(turns, int)
            counts.append(turns)
    return counts


def _the_record_and_the_prompt(body: Mapping[str, object]) -> str:
    """The one text block of the last user message that carries the record: the record, then the prompt (Claude Code adds a
    newline after it)."""
    (block,) = [text for text in _user_texts(body) if "<conversation_history" in text]
    return block


async def test_a_new_session_is_given_the_earlier_messages_in_front_of_the_prompt(
    tmp_path: Path, workspace: Path
) -> None:
    earlier = _Earlier()
    async with ScriptedAnthropicApi(lambda _body: Reply((Say("Plum."),))) as api:
        pool = _pool(_config(api, tmp_path), RecordingStore())
        try:
            events = await _turn(pool, workspace, earlier)
        finally:
            await pool.close_all()

    block = _the_record_and_the_prompt(api.requests[-1])
    assert events[-1].type is RuntimeEventType.DONE
    assert _relayed(events) == [2]
    assert earlier.asked == 1
    assert block.index("my secret fruit is plum") < block.index("Noted, plum it is.") < block.index(_PROMPT)
    assert block.rstrip().endswith(_PROMPT)
    assert block.count("</conversation_history") == 1


async def test_a_session_that_continues_is_given_nothing_and_the_provider_is_not_asked(
    tmp_path: Path, workspace: Path
) -> None:
    earlier = _Earlier()
    async with ScriptedAnthropicApi(lambda _body: Reply((Say("Plum."),))) as api:
        pool = _pool(_config(api, tmp_path), RecordingStore())
        try:
            await _turn(pool, workspace, earlier)
            asked_for_the_first = earlier.asked
            continued = await _turn(pool, workspace, earlier)
        finally:
            await pool.close_all()

    assert continued[-1].type is RuntimeEventType.DONE
    assert continuity_notices(continued) == []
    assert _relayed(continued) == []
    assert earlier.asked == asked_for_the_first == 1
    assert _user_texts(api.requests[-1])[-1].rstrip() == _PROMPT
    assert not [text for text in _user_texts(api.requests[-1]) if "<conversation_history" in text]


async def test_a_resume_that_claude_does_not_know_starts_over_with_the_earlier_messages(
    tmp_path: Path, workspace: Path
) -> None:
    earlier = _Earlier()
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord("0b1c2d3e-4f50-4a6b-8c7d-9e0f1a2b3c4d", str(workspace.resolve()))
    async with ScriptedAnthropicApi(lambda _body: Reply((Say("Plum."),))) as api:
        pool = _pool(_config(api, tmp_path), store)
        try:
            events = await _turn(pool, workspace, earlier)
        finally:
            await pool.close_all()

    block = _the_record_and_the_prompt(api.requests[-1])
    assert events[-1].type is RuntimeEventType.DONE
    assert continuity_notices(events) == [ContinuityStatus.SESSION_EXPIRED]
    assert _relayed(events) == [2]
    assert block.index("my secret fruit is plum") < block.index(_PROMPT)
    assert block.rstrip().endswith(_PROMPT)
