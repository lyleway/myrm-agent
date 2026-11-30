"""The threads of a Codex app server, listed and read: pagination, filters, and what each failure means to the caller.

The server here is ``_threads_server.py``, a stand-in that answers only the thread requests; what a real Codex answers
(including the folder a thread is filed under) is checked in ``test_codex_sessions_real``.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts.codex_sessions import CodexSessionSource
from myrm_agent_harness.runtime.context.transcripts.sessions import (
    MAX_PAGE_SIZE,
    SessionSourceError,
    SessionSourceErrorCode,
)
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

SERVER = Path(__file__).parent / "_threads_server.py"

type Scenario = Mapping[str, object]
type SourceFactory = Callable[[Scenario], CodexSessionSource]


def _thread(index: int, *, cwd: str = "/work/app", name: str | None = None) -> dict[str, object]:
    return {
        "id": f"thread-{index}",
        "preview": f"prompt {index}\nmore",
        "name": name,
        "cwd": cwd,
        "createdAt": 1000 + index,
        "updatedAt": 2000 + index,
    }


def _turn(index: int) -> dict[str, object]:
    prompt = {"type": "userMessage", "id": f"u{index}", "content": [{"type": "text", "text": f"question {index}"}]}
    answer = {"type": "agentMessage", "id": f"a{index}", "text": f"answer {index}"}
    return {"id": f"turn-{index}", "items": [prompt, answer], "itemsView": "full", "startedAt": index}


@pytest.fixture
def source_for(tmp_path: Path) -> SourceFactory:
    def make(scenario: Scenario) -> CodexSessionSource:
        path = tmp_path / "scenario.json"
        path.write_text(json.dumps(scenario))
        config = RuntimeConfig(
            backend_type="app_server",
            command=sys.executable,
            args=[str(SERVER)],
            env={"THREADS_SCENARIO": str(path)},
        )
        return CodexSessionSource("codex", config)

    return make


def _requests(tmp_path: Path, method: str) -> list[Mapping[str, object]]:
    lines = (tmp_path / "requests.jsonl").read_text().splitlines()
    return [entry["params"] for entry in map(json.loads, lines) if entry["method"] == method]


async def test_the_threads_are_listed_as_the_server_orders_them_with_a_title_each(source_for: SourceFactory) -> None:
    threads = [_thread(3), _thread(2, name="Named by the user"), _thread(1)]

    page = await source_for({"threads": threads}).list_sessions()

    assert [(s.session_id, s.title) for s in page.sessions] == [
        ("thread-3", "prompt 3"),
        ("thread-2", "Named by the user"),
        ("thread-1", "prompt 1"),
    ]
    assert (page.sessions[0].cwd, page.sessions[0].created_at, page.sessions[0].updated_at) == (
        "/work/app",
        1003.0,
        2003.0,
    )
    assert page.next_cursor is None


async def test_a_thread_with_nothing_asked_in_it_is_not_listed(source_for: SourceFactory) -> None:
    empty = {**_thread(1), "preview": "", "name": None}

    page = await source_for({"threads": [empty, _thread(2)]}).list_sessions()

    assert [s.session_id for s in page.sessions] == ["thread-2"]


async def test_the_server_cursor_pages_through_the_list(source_for: SourceFactory) -> None:
    source = source_for({"threads": [_thread(index) for index in range(5, 0, -1)]})

    first = await source.list_sessions(limit=2)
    second = await source.list_sessions(limit=2, cursor=first.next_cursor)
    third = await source.list_sessions(limit=2, cursor=second.next_cursor)

    assert [[s.session_id for s in page.sessions] for page in (first, second, third)] == [
        ["thread-5", "thread-4"],
        ["thread-3", "thread-2"],
        ["thread-1"],
    ]
    assert third.next_cursor is None


async def test_a_page_is_asked_for_newest_first_by_the_time_of_last_use(
    source_for: SourceFactory, tmp_path: Path
) -> None:
    await source_for({"threads": [_thread(1)]}).list_sessions(limit=10_000)

    (params,) = _requests(tmp_path, "thread/list")
    assert params["sortKey"] == "updated_at"
    assert params["sortDirection"] == "desc"
    assert params["limit"] == MAX_PAGE_SIZE


async def test_only_the_threads_of_the_folder_asked_for_are_listed(source_for: SourceFactory) -> None:
    threads = [_thread(2, cwd="/work/other"), _thread(1, cwd="/work/app")]

    page = await source_for({"threads": threads}).list_sessions(cwd="/work/app")

    assert [s.session_id for s in page.sessions] == ["thread-1"]


async def test_a_folder_reached_by_a_link_is_asked_for_under_both_of_its_names(
    source_for: SourceFactory, tmp_path: Path
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)

    await source_for({"threads": []}).list_sessions(cwd=str(link))

    (params,) = _requests(tmp_path, "thread/list")
    assert params["cwd"] == [str(link), str(real.resolve())]


async def test_a_cursor_the_server_did_not_issue_is_invalid(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"threads": [_thread(1)]}).list_sessions(cursor="not-a-cursor")

    assert failure.value.code is SessionSourceErrorCode.INVALID_CURSOR


async def test_a_thread_is_read_whole_across_the_pages_of_its_turns(source_for: SourceFactory, tmp_path: Path) -> None:
    turns = [_turn(index) for index in range(250)]
    scenario = {"threads": [_thread(1, name="Whole thread")], "turns": {"thread-1": turns}}

    result = await source_for(scenario).read_session("thread-1")

    assert result.session_id == "thread-1"
    assert result.title == "Whole thread"
    assert result.source_platform == "codex"
    assert (result.created_at, result.updated_at) == (1001.0, 2001.0)
    assert result.detected_workspace_hint == "/work/app"
    assert len(result.turns) == 500
    assert result.turns[0].content == "question 0"
    assert result.turns[-1].content == "answer 249"
    asked = _requests(tmp_path, "thread/turns/list")
    assert [params.get("cursor") for params in asked] == [None, "100", "200"]
    assert all(params["itemsView"] == "full" and params["sortDirection"] == "asc" for params in asked)


async def test_a_thread_that_is_not_there_is_not_found(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"threads": [_thread(1)], "turns": {}}).read_session("thread-404")

    assert failure.value.code is SessionSourceErrorCode.NOT_FOUND


async def test_a_server_that_never_ends_its_pages_is_not_followed_forever(source_for: SourceFactory) -> None:
    scenario = {"threads": [_thread(1)], "turns": {"thread-1": [_turn(0)]}, "loop_cursor": True}

    result = await source_for(scenario).read_session("thread-1")

    assert [turn.content for turn in result.turns] == ["question 0", "answer 0"]


async def test_a_server_that_dies_while_answering_is_unavailable(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"threads": [_thread(1)], "exit_on": "thread/list"}).list_sessions()

    assert failure.value.code is SessionSourceErrorCode.UNAVAILABLE


async def test_a_command_that_is_not_there_is_unavailable(tmp_path: Path) -> None:
    config = RuntimeConfig(backend_type="app_server", command=str(tmp_path / "no-such-codex"))

    with pytest.raises(SessionSourceError) as failure:
        await CodexSessionSource("codex", config).list_sessions()

    assert failure.value.code is SessionSourceErrorCode.UNAVAILABLE


async def test_a_server_older_than_the_host_speaks_to_is_unavailable_with_the_reason(source_for: SourceFactory) -> None:
    with pytest.raises(SessionSourceError) as failure:
        await source_for({"threads": [], "server_version": "0.1.0"}).list_sessions()

    assert failure.value.code is SessionSourceErrorCode.UNAVAILABLE
    assert "too old" in failure.value.message


def test_a_source_needs_the_command_that_starts_the_server() -> None:
    with pytest.raises(ValueError, match="command"):
        CodexSessionSource("codex", RuntimeConfig(backend_type="app_server"))
