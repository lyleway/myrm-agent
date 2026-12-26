"""The conversations an ACP agent keeps: when it lists them, how a page ends, and what each refusal means to the caller.

The agent here is ``_acp_history_agent.py``, a stand-in that lists and replays a scenario; what a real agent lists and
replays is checked in ``test_acp_sessions_real``.
"""

from __future__ import annotations

import json
import stat
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts.acp_sessions import AcpSessionSource
from myrm_agent_harness.runtime.context.transcripts.sessions import SessionSourceError, SessionSourceErrorCode
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig
from tests.toolkits.acp.adapter_engine import add_to_registry

AGENT = Path(__file__).parent / "_acp_history_agent.py"

type Scenario = Mapping[str, object]
type SourceFactory = Callable[[Scenario], AcpSessionSource]


def _session(index: int, *, cwd: str = "/work/app") -> dict[str, object]:
    return {
        "id": f"session-{index}",
        "cwd": cwd,
        "title": f"Title {index}\nmore",
        "updated_at": f"2026-11-29T10:00:0{index}Z",
        "history": [
            {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": f"question {index}"}},
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"answer {index}"}},
        ],
    }


@pytest.fixture
def source_for(tmp_path: Path) -> SourceFactory:
    def make(scenario: Scenario) -> AcpSessionSource:
        path = tmp_path / "scenario.json"
        path.write_text(json.dumps(scenario))
        config = RuntimeConfig(backend_type="acp", command=sys.executable, args=[str(AGENT), str(path)])
        return AcpSessionSource("agent", config)

    return make


async def test_the_sessions_the_agent_lists_are_listed_as_it_says_them(source_for: SourceFactory) -> None:
    page = await source_for({"sessions": [_session(2), _session(1, cwd="/work/other")]}).list_sessions()

    assert [(s.session_id, s.title, s.cwd) for s in page.sessions] == [
        ("session-2", "Title 2", "/work/app"),
        ("session-1", "Title 1", "/work/other"),
    ]
    assert page.sessions[0].updated_at == 1_795_946_402.0  # 2026-11-29T10:00:02Z
    assert page.sessions[0].created_at == 0.0
    assert page.next_cursor is None


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in command is a shell script")
async def test_an_agent_reached_through_an_adapter_is_read_through_its_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_to_registry(monkeypatch)
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"sessions": [_session(1)]}))
    adapter = tmp_path / "relay-acp"  # the only file there is: nothing is named like the agent itself
    adapter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{AGENT}" "$@"\n', encoding="utf-8")
    adapter.chmod(adapter.stat().st_mode | stat.S_IXUSR)
    config = RuntimeConfig(backend_type="acp", command=str(tmp_path / "relay"), args=[str(scenario)])

    page = await AcpSessionSource("agent", config).list_sessions()

    assert [s.session_id for s in page.sessions] == ["session-1"]


async def test_only_the_sessions_of_the_folder_asked_for_are_listed(source_for: SourceFactory) -> None:
    scenario = {"sessions": [_session(2, cwd="/work/other"), _session(1)]}

    page = await source_for(scenario).list_sessions(cwd="/work/app")

    assert [s.session_id for s in page.sessions] == ["session-1"]


async def test_the_agents_cursor_pages_through_its_list(source_for: SourceFactory) -> None:
    source = source_for({"sessions": [_session(index) for index in range(3)], "page_size": 2})

    first = await source.list_sessions()
    second = await source.list_sessions(cursor=first.next_cursor)

    assert [[s.session_id for s in page.sessions] for page in (first, second)] == [
        ["session-0", "session-1"],
        ["session-2"],
    ]
    assert second.next_cursor is None


@pytest.mark.parametrize("updated_at", [None, "yesterday"])
async def test_a_session_without_a_title_or_a_time_it_can_be_told_by_is_still_a_session(
    source_for: SourceFactory, updated_at: str | None
) -> None:
    untitled = {**_session(1), "title": None, "updated_at": updated_at}

    page = await source_for({"sessions": [untitled]}).list_sessions()

    assert [(s.session_id, s.title, s.updated_at) for s in page.sessions] == [("session-1", "", 0.0)]


async def test_an_agent_that_did_not_advertise_a_list_has_no_conversation_to_take(source_for: SourceFactory) -> None:
    source = source_for({"sessions": [_session(1)], "list": False})

    with pytest.raises(SessionSourceError) as listing:
        await source.list_sessions()
    # Its replay is not offered either: nobody can pick the conversation it would replay.
    with pytest.raises(SessionSourceError) as reading:
        await source.read_session("session-1", cwd="/work/app")

    assert listing.value.code is SessionSourceErrorCode.UNSUPPORTED
    assert reading.value.code is SessionSourceErrorCode.UNSUPPORTED


async def test_a_session_is_read_by_loading_it_and_keeping_what_the_agent_replays(source_for: SourceFactory) -> None:
    result = await source_for({"sessions": [_session(1)]}).read_session("session-1", cwd="/work/app")

    assert (result.session_id, result.title, result.source_platform) == ("session-1", "question 1", "acp")
    assert result.detected_workspace_hint == "/work/app"
    assert [turn.content for turn in result.turns] == ["question 1", "answer 1"]


async def test_an_agent_that_does_not_replay_its_sessions_has_no_conversation_to_take(
    source_for: SourceFactory,
) -> None:
    source = source_for({"sessions": [_session(1)], "load": False})

    with pytest.raises(SessionSourceError) as reading:
        await source.read_session("session-1", cwd="/work/app")
    # Its list is not offered either: the conversations on it cannot be taken.
    with pytest.raises(SessionSourceError) as listing:
        await source.list_sessions()

    assert reading.value.code is SessionSourceErrorCode.UNSUPPORTED
    assert listing.value.code is SessionSourceErrorCode.UNSUPPORTED


async def test_a_session_is_not_found_by_another_folder_than_the_one_it_ran_in(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"sessions": [_session(1)]}).read_session("session-1", cwd="/work/other")

    assert failure.value.code is SessionSourceErrorCode.NOT_FOUND


async def test_a_session_the_agent_does_not_know_is_not_found(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"sessions": [_session(1)]}).read_session("session-404", cwd="/work/app")

    assert failure.value.code is SessionSourceErrorCode.NOT_FOUND


async def test_a_session_is_not_read_without_the_folder_it_ran_in(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"sessions": [_session(1)]}).read_session("session-1")

    assert failure.value.code is SessionSourceErrorCode.NOT_FOUND
    assert "folder" in failure.value.message


async def test_an_agent_that_wants_a_login_first_is_unavailable_not_empty_or_missing(source_for: SourceFactory) -> None:
    source = source_for({"sessions": [_session(1)], "login": True})

    with pytest.raises(SessionSourceError) as listing:
        await source.list_sessions()
    with pytest.raises(SessionSourceError) as reading:
        await source.read_session("session-1", cwd="/work/app")

    assert listing.value.code is SessionSourceErrorCode.UNAVAILABLE
    assert reading.value.code is SessionSourceErrorCode.UNAVAILABLE


async def test_a_command_that_is_not_there_is_unavailable(tmp_path: Path) -> None:
    config = RuntimeConfig(backend_type="acp", command=str(tmp_path / "no-such-agent"))

    with pytest.raises(SessionSourceError) as failure:
        await AcpSessionSource("agent", config).list_sessions()

    assert failure.value.code is SessionSourceErrorCode.UNAVAILABLE


async def test_a_missing_adapter_is_unavailable_and_names_its_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_to_registry(monkeypatch)
    config = RuntimeConfig(backend_type="acp", command=str(tmp_path / "relay"), args=["--list"])

    with pytest.raises(SessionSourceError) as failure:
        await AcpSessionSource("agent", config).list_sessions()

    assert failure.value.code is SessionSourceErrorCode.UNAVAILABLE
    assert "relay-acp-bridge@1.2.3" in failure.value.message


def test_a_source_needs_the_command_that_starts_the_agent() -> None:
    with pytest.raises(ValueError, match="command"):
        AcpSessionSource("agent", RuntimeConfig(backend_type="acp"))
