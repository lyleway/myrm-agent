"""The sessions Claude Code keeps under its home: which are listed, in what order, and how a list is paged.

The files here are written the way Claude Code writes them (``projects/<folder>/<session>.jsonl``, one entry per line);
what a real Claude Code leaves behind is checked in ``test_claude_sessions_real``.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts import claude_sessions
from myrm_agent_harness.runtime.context.transcripts.claude_sessions import ClaudeSessionSource, project_folder
from myrm_agent_harness.runtime.context.transcripts.sessions import (
    MAX_PAGE_SIZE,
    SessionSourceError,
    SessionSourceErrorCode,
)


def _write(
    home: Path,
    session_id: str,
    prompt: str | None,
    *,
    cwd: str = "/Users/dev/app",
    modified: int = 1_700_000_000,
    folder: str | None = None,
    name: str | None = None,
) -> Path:
    """A session file with ``prompt`` as its first prompt (None: a file in which nobody asked anything)."""
    directory = home / "projects" / (folder or project_folder(cwd))
    directory.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, object]] = [{"type": "file-history-snapshot", "messageId": "m", "snapshot": {}}]
    if prompt is not None:
        entries.append(
            {
                "type": "user",
                "uuid": f"{session_id}-u",
                "parentUuid": None,
                "cwd": cwd,
                "timestamp": "2026-10-26T07:48:36.024Z",
                "message": {"role": "user", "content": prompt},
            }
        )
        entries.append(
            {
                "type": "assistant",
                "uuid": f"{session_id}-a",
                "parentUuid": f"{session_id}-u",
                "cwd": cwd,
                "timestamp": "2026-10-26T07:48:40.000Z",
                "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
            }
        )
    path = directory / (name or f"{session_id}.jsonl")
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n")
    os.utime(path, (modified, modified))
    return path


async def test_sessions_are_listed_newest_first_with_what_a_list_needs(tmp_path: Path) -> None:
    _write(tmp_path, "old", "first question", modified=1_700_000_000)
    _write(tmp_path, "new", "  second\nquestion  ", modified=1_700_000_500, cwd="/Users/dev/other")

    page = await ClaudeSessionSource(tmp_path).list_sessions()

    assert [(s.session_id, s.title, s.cwd) for s in page.sessions] == [
        ("new", "second", "/Users/dev/other"),
        ("old", "first question", "/Users/dev/app"),
    ]
    assert page.sessions[0].updated_at == 1_700_000_500.0
    assert page.sessions[0].created_at == 1_793_000_916.024
    assert page.next_cursor is None


async def test_what_is_not_a_conversation_someone_had_is_not_listed(tmp_path: Path) -> None:
    _write(tmp_path, "real", "a real question")
    _write(tmp_path, "silent", None)
    _write(tmp_path, "x", "a sub-agent's own file", name="agent-abc123.jsonl")
    _write(tmp_path, "notes", "not a session file", name="notes.txt")
    (tmp_path / "projects" / project_folder("/Users/dev/app") / "empty.jsonl").write_text("")

    page = await ClaudeSessionSource(tmp_path).list_sessions()

    assert [s.session_id for s in page.sessions] == ["real"]


def test_the_folder_of_a_working_directory_is_named_by_turning_everything_but_letters_and_digits_into_dashes() -> None:
    assert project_folder("/Users/dev/my_app 2.0/src") == "-Users-dev-my-app-2-0-src"
    assert project_folder("C:\\Users\\dev\\app") == "C--Users-dev-app"


async def test_a_home_with_no_sessions_lists_nothing(tmp_path: Path) -> None:
    assert (await ClaudeSessionSource(tmp_path).list_sessions()).sessions == ()


async def test_only_the_sessions_of_the_folder_asked_for_are_listed(tmp_path: Path) -> None:
    _write(tmp_path, "app", "in the app", cwd="/Users/dev/app")
    _write(tmp_path, "other", "elsewhere", cwd="/Users/dev/other")

    page = await ClaudeSessionSource(tmp_path).list_sessions(cwd="/Users/dev/app")

    assert [s.session_id for s in page.sessions] == ["app"]


async def test_two_folders_that_share_a_folder_name_are_told_apart_by_what_the_sessions_recorded(
    tmp_path: Path,
) -> None:
    # ``/Users/dev/a-b`` and ``/Users/dev/a/b`` are both filed under ``-Users-dev-a-b``.
    _write(tmp_path, "dash", "in a-b", cwd="/Users/dev/a-b")
    _write(tmp_path, "nested", "in a/b", cwd="/Users/dev/a/b")

    page = await ClaudeSessionSource(tmp_path).list_sessions(cwd="/Users/dev/a/b")

    assert [s.session_id for s in page.sessions] == ["nested"]


async def test_a_list_pages_without_repeating_or_skipping_a_session(tmp_path: Path) -> None:
    for index in range(5):
        _write(tmp_path, f"s{index}", f"question {index}", modified=1_700_000_000 + index)
    source = ClaudeSessionSource(tmp_path)

    first = await source.list_sessions(limit=2)
    second = await source.list_sessions(limit=2, cursor=first.next_cursor)
    third = await source.list_sessions(limit=2, cursor=second.next_cursor)

    assert [[s.session_id for s in page.sessions] for page in (first, second, third)] == [
        ["s4", "s3"],
        ["s2", "s1"],
        ["s0"],
    ]
    assert first.next_cursor is not None and second.next_cursor is not None
    assert third.next_cursor is None


async def test_sessions_last_used_at_the_same_moment_still_page_in_one_order(tmp_path: Path) -> None:
    for session_id in ("a", "b", "c", "d"):
        _write(tmp_path, session_id, f"question {session_id}", modified=1_700_000_000)
    source = ClaudeSessionSource(tmp_path)

    first = await source.list_sessions(limit=3)
    second = await source.list_sessions(limit=3, cursor=first.next_cursor)

    assert [s.session_id for s in (*first.sessions, *second.sessions)] == ["d", "c", "b", "a"]


async def test_the_last_page_says_so_even_when_it_is_full(tmp_path: Path) -> None:
    for index in range(4):
        _write(tmp_path, f"s{index}", f"question {index}", modified=1_700_000_000 + index)
    source = ClaudeSessionSource(tmp_path)

    first = await source.list_sessions(limit=2)
    second = await source.list_sessions(limit=2, cursor=first.next_cursor)

    assert len(second.sessions) == 2
    assert second.next_cursor is None


async def test_a_session_with_no_prompt_does_not_take_a_place_on_a_page(tmp_path: Path) -> None:
    _write(tmp_path, "s1", "question one", modified=1_700_000_001)
    _write(tmp_path, "silent", None, modified=1_700_000_002)
    _write(tmp_path, "s0", "question zero", modified=1_700_000_000)

    page = await ClaudeSessionSource(tmp_path).list_sessions(limit=2)

    assert [s.session_id for s in page.sessions] == ["s1", "s0"]
    assert page.next_cursor is None


async def test_only_the_head_of_a_huge_file_is_looked_at_for_the_folder(tmp_path: Path) -> None:
    directory = tmp_path / "projects" / project_folder("/Users/dev/app")
    directory.mkdir(parents=True)
    prompt = {"type": "user", "uuid": "u", "message": {"role": "user", "content": "question"}}
    pasted = {"type": "attachment", "uuid": "a", "attachment": {"content": "x" * (5 * 1024 * 1024)}}
    late = {"type": "assistant", "uuid": "b", "cwd": "/Users/dev/app", "message": {"role": "assistant", "content": []}}
    (directory / "huge.jsonl").write_text("\n".join(json.dumps(entry) for entry in (prompt, pasted, late)) + "\n")

    page = await ClaudeSessionSource(tmp_path).list_sessions()

    # Looked for no further than the first few megabytes, the folder is not known; the conversation is still listed.
    assert [(s.session_id, s.title, s.cwd) for s in page.sessions] == [("huge", "question", None)]


async def test_a_page_never_holds_more_than_the_most_a_page_may(tmp_path: Path) -> None:
    for index in range(MAX_PAGE_SIZE + 5):
        _write(tmp_path, f"s{index:03}", f"question {index}", modified=1_700_000_000 + index)
    source = ClaudeSessionSource(tmp_path)

    huge = await source.list_sessions(limit=10_000)
    none_asked = await source.list_sessions(limit=0)

    assert len(huge.sessions) == MAX_PAGE_SIZE
    assert huge.next_cursor is not None
    assert len(none_asked.sessions) == 1


@pytest.mark.parametrize("cursor", ["garbage", "12", ":abc", "abc:def", ""])
async def test_a_cursor_this_source_did_not_issue_is_invalid(tmp_path: Path, cursor: str) -> None:
    _write(tmp_path, "s", "question")

    with pytest.raises(SessionSourceError) as failure:
        await ClaudeSessionSource(tmp_path).list_sessions(cursor=cursor)

    assert failure.value.code is SessionSourceErrorCode.INVALID_CURSOR


async def test_a_session_is_read_by_its_id_wherever_its_folder_is(tmp_path: Path) -> None:
    _write(tmp_path, "abc-123", "what is this", cwd="/Users/dev/app")

    result = await ClaudeSessionSource(tmp_path).read_session("abc-123")

    assert (result.session_id, result.title, result.detected_workspace_hint) == (
        "abc-123",
        "what is this",
        "/Users/dev/app",
    )
    assert [turn.content for turn in result.turns] == ["what is this", "ok"]


@pytest.mark.parametrize("session_id", ["missing", "", "../outside", "a/b", "..", ".hidden", "x" * 200])
async def test_a_session_that_is_not_there_or_not_an_id_is_not_found(tmp_path: Path, session_id: str) -> None:
    _write(tmp_path, "present", "question")
    # One step up from a project folder: where ``../outside`` would land if an id were taken as a path.
    shutil.copy(next(tmp_path.glob("projects/*/present.jsonl")), tmp_path / "projects" / "outside.jsonl")

    with pytest.raises(SessionSourceError) as failure:
        await ClaudeSessionSource(tmp_path).read_session(session_id)

    assert failure.value.code is SessionSourceErrorCode.NOT_FOUND


async def test_a_session_larger_than_a_host_reads_is_refused_before_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, "huge", "question")
    monkeypatch.setattr(claude_sessions, "_MAX_SESSION_BYTES", path.stat().st_size - 1)

    with pytest.raises(SessionSourceError) as failure:
        await ClaudeSessionSource(tmp_path).read_session("huge")

    assert failure.value.code is SessionSourceErrorCode.TOO_LARGE


async def test_a_session_exactly_at_the_limit_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path, "edge", "question")
    monkeypatch.setattr(claude_sessions, "_MAX_SESSION_BYTES", path.stat().st_size)

    result = await ClaudeSessionSource(tmp_path).read_session("edge")

    assert result.title == "question"


async def test_a_file_that_cannot_be_read_is_unavailable_not_a_crash(tmp_path: Path) -> None:
    path = _write(tmp_path, "locked", "question")
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("this account reads files whatever their mode")
        with pytest.raises(SessionSourceError) as failure:
            await ClaudeSessionSource(tmp_path).read_session("locked")
    finally:
        path.chmod(0o644)

    assert failure.value.code is SessionSourceErrorCode.UNAVAILABLE
