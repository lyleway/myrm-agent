"""The extra folders of a turn through the real ACP SDK, against the scripted agent that reports what a session was opened with."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.status_updates import ROOTS_NOT_ATTACHED_STATUS, ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import RuntimeEvent, RuntimeEventType

from ._fakes import MemorySessionStore, continuity_notices, make_pool, run_turn

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the scripted ACP agent is exercised on POSIX only")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def folders(tmp_path: Path) -> tuple[str, str]:
    first, second = tmp_path / "first", tmp_path / "second repo"
    first.mkdir()
    second.mkdir()
    return str(first), str(second)


async def _ask(
    pool: RuntimePool, prompt: str, workspace: Path, roots: list[str] | None, session_id: str = "chat-1"
) -> tuple[str, list[RuntimeEvent]]:
    return await run_turn(pool, [], workspace=workspace, prompt=prompt, session_id=session_id, roots=roots)


def _reported(text: str) -> list[str]:
    assert text.startswith("[roots] ")
    reported: list[str] = json.loads(text.removeprefix("[roots] "))
    return reported


def _write(path: Path) -> str:
    """The prompt that makes the scripted agent write ``path`` through the host's ``fs/write_text_file``."""
    return "/write " + json.dumps({"path": str(path), "content": "from the agent"})


def _roots_notices(events: list[RuntimeEvent]) -> list[RuntimeEvent]:
    return [
        e for e in events if e.type is RuntimeEventType.STATUS_UPDATE and e.data["status"] == ROOTS_NOT_ATTACHED_STATUS
    ]


class TestAnAgentThatAdvertisedAdditionalDirectories:
    async def test_the_session_is_opened_with_the_folders_of_the_turn(
        self, workspace: Path, folders: tuple[str, str]
    ) -> None:
        pool = make_pool("--roots")
        try:
            text, events = await _ask(pool, "/roots", workspace, list(folders))
        finally:
            await pool.close_all()

        assert _reported(text) == list(folders)
        assert _roots_notices(events) == []

    async def test_a_turn_without_folders_opens_a_session_with_none(self, workspace: Path) -> None:
        pool = make_pool("--roots")
        try:
            text, events = await _ask(pool, "/roots", workspace, None)
        finally:
            await pool.close_all()

        assert _reported(text) == []
        assert _roots_notices(events) == []

    async def test_the_next_turn_with_the_same_folders_stays_in_the_same_session(
        self, workspace: Path, folders: tuple[str, str]
    ) -> None:
        pool = make_pool("--roots")
        try:
            first, _ = await _ask(pool, "/session", workspace, list(folders))
            second, events = await _ask(pool, "/session", workspace, list(reversed(folders)))
        finally:
            await pool.close_all()

        assert first == second
        assert continuity_notices(events) == []

    async def test_a_changed_set_reopens_the_session_through_resume_and_the_conversation_goes_on(
        self, workspace: Path, folders: tuple[str, str], tmp_path: Path
    ) -> None:
        state = ["--state-file", str(tmp_path / "agent-state.json")]
        pool = make_pool("--roots", "--resume", *state, session_store=MemorySessionStore())
        try:
            await _ask(pool, "one", workspace, [folders[0]])
            session, _ = await _ask(pool, "/session", workspace, [folders[0]])
            widened, events = await _ask(pool, "/roots", workspace, list(folders))
            history, _ = await _ask(pool, "/history", workspace, list(folders))
            same_session, _ = await _ask(pool, "/session", workspace, list(folders))
            narrowed, _ = await _ask(pool, "/roots", workspace, None)
        finally:
            await pool.close_all()

        assert _reported(widened) == list(folders)
        assert continuity_notices(events) == []
        assert history == "[history] one|/session|/roots"
        assert same_session == session
        assert _reported(narrowed) == []

    async def test_a_changed_set_reopens_the_session_through_load_when_that_is_all_the_agent_can_do(
        self, workspace: Path, folders: tuple[str, str], tmp_path: Path
    ) -> None:
        state = ["--state-file", str(tmp_path / "agent-state.json")]
        pool = make_pool("--roots", "--load", *state, session_store=MemorySessionStore())
        try:
            await _ask(pool, "one", workspace, [folders[0]])
            reopened, events = await _ask(pool, "/roots", workspace, list(folders))
        finally:
            await pool.close_all()

        assert _reported(reopened) == list(folders)
        assert continuity_notices(events) == []

    async def test_an_agent_that_cannot_reopen_a_session_starts_a_new_one_and_says_so(
        self, workspace: Path, folders: tuple[str, str]
    ) -> None:
        pool = make_pool("--roots")
        try:
            await _ask(pool, "one", workspace, [folders[0]])
            text, events = await _ask(pool, "/history", workspace, list(folders))
        finally:
            await pool.close_all()

        assert text == "[history] "
        assert continuity_notices(events) == [ContinuityStatus.SESSION_EXPIRED]

    async def test_the_agent_may_write_a_file_in_a_folder_of_the_turn_and_in_no_other_place(
        self, workspace: Path, folders: tuple[str, str], tmp_path: Path
    ) -> None:
        pool = make_pool("--roots", permission_mode="allow_all")
        try:
            inside, _ = await _ask(pool, _write(Path(folders[1]) / "note.txt"), workspace, list(folders))
            outside, _ = await _ask(pool, _write(tmp_path / "elsewhere.txt"), workspace, list(folders))
        finally:
            await pool.close_all()

        assert inside == "[write] ok"
        assert (Path(folders[1]) / "note.txt").read_text() == "from the agent"
        assert outside.startswith("[write] error -32602 ")
        assert not (tmp_path / "elsewhere.txt").exists()

    async def test_a_folder_of_an_earlier_turn_is_not_served_once_the_turn_names_other_folders(
        self, workspace: Path, folders: tuple[str, str], tmp_path: Path
    ) -> None:
        state = ["--state-file", str(tmp_path / "agent-state.json")]
        pool = make_pool("--roots", "--resume", *state, session_store=MemorySessionStore(), permission_mode="allow_all")
        try:
            await _ask(pool, _write(Path(folders[0]) / "first.txt"), workspace, [folders[0]])
            narrowed, _ = await _ask(pool, _write(Path(folders[0]) / "again.txt"), workspace, [folders[1]])
        finally:
            await pool.close_all()

        assert narrowed.startswith("[write] error -32602 ")
        assert not (Path(folders[0]) / "again.txt").exists()


class TestAnAgentThatDidNot:
    async def test_the_turn_runs_in_the_workspace_alone_and_opens_with_a_notice_naming_how_many(
        self, workspace: Path, folders: tuple[str, str]
    ) -> None:
        pool = make_pool()
        try:
            text, events = await _ask(pool, "/roots", workspace, list(folders))
        finally:
            await pool.close_all()

        assert _reported(text) == []
        (notice,) = _roots_notices(events)
        assert notice.data["roots"] == 2
        assert events[-1].type is RuntimeEventType.DONE

    async def test_a_folder_it_was_not_given_is_not_written_for_it(
        self, workspace: Path, folders: tuple[str, str]
    ) -> None:
        pool = make_pool(permission_mode="allow_all")
        try:
            text, _ = await _ask(pool, _write(Path(folders[0]) / "note.txt"), workspace, list(folders))
        finally:
            await pool.close_all()

        assert text.startswith("[write] error -32602 ")
        assert not (Path(folders[0]) / "note.txt").exists()

    async def test_every_turn_says_it_again_and_the_session_is_never_reopened_for_it(
        self, workspace: Path, folders: tuple[str, str]
    ) -> None:
        pool = make_pool()
        try:
            first, _ = await _ask(pool, "/session", workspace, [folders[0]])
            second, events = await _ask(pool, "/session", workspace, list(folders))
        finally:
            await pool.close_all()

        assert first == second
        assert [e.data["roots"] for e in _roots_notices(events)] == [2]
        assert continuity_notices(events) == []
