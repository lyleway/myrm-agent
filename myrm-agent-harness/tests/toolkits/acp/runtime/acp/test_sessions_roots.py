"""The extra folders of a turn reach an ACP session as ``additionalDirectories``, and a session runs with exactly the set the
turn names: a folder the host stopped naming must stop being reachable, so a changed set reopens the session.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from acp import RequestError

from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AUTH_REQUIRED_CODE, AgentSessions
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord
from tests.toolkits.acp.host_paths import absolute

from ._fakes import MemorySessionStore

_WORKSPACE = absolute("tmp", "ws")
_TAKES_ROOTS = AgentCapabilities(additional_directories=True)
_CAN_RESUME = AgentCapabilities(additional_directories=True, resume_session=True)
_CAN_LOAD = AgentCapabilities(additional_directories=True, load_session=True)


def _connection() -> MagicMock:
    conn = MagicMock()
    conn.new_session = AsyncMock(side_effect=[MagicMock(session_id=f"sess-{n}", modes=None) for n in range(1, 5)])
    conn.resume_session = AsyncMock(return_value=MagicMock(modes=None))
    conn.load_session = AsyncMock(return_value=MagicMock(modes=None))
    return conn


class TestOpening:
    async def test_a_new_session_is_opened_with_the_folders_in_the_order_given(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, None)
        conn = _connection()

        opened = await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/b", "/a"])

        conn.new_session.assert_awaited_once_with(cwd=_WORKSPACE, additional_directories=["/b", "/a"], mcp_servers=None)
        assert opened.roots == ("/b", "/a")

    async def test_an_agent_that_did_not_advertise_the_capability_is_given_none_and_runs_with_none(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, None)
        conn = _connection()

        first = await sessions.open(conn, "chat-1", AgentCapabilities(), None, ["/a", "/b"])
        second = await sessions.open(conn, "chat-1", AgentCapabilities(), None, ["/a", "/b"])

        conn.new_session.assert_awaited_once_with(cwd=_WORKSPACE, additional_directories=None, mcp_servers=None)
        assert (first.roots, second.roots) == ((), ())

    async def test_a_session_given_back_is_reopened_with_the_folders_of_this_turn(self) -> None:
        store = MemorySessionStore()
        store.records["chat-1"] = CliSessionRecord("sess-9", _WORKSPACE)
        conn = _connection()

        resumed = await AgentSessions("agent", _WORKSPACE, store).open(conn, "chat-1", _CAN_RESUME, None, ["/a"])
        resume_kwargs = conn.resume_session.await_args.kwargs
        loaded = await AgentSessions("agent", _WORKSPACE, store).open(conn, "chat-1", _CAN_LOAD, None, ["/a", "/b"])
        load_kwargs = conn.load_session.await_args.kwargs

        assert (resume_kwargs["session_id"], resume_kwargs["additional_directories"]) == ("sess-9", ["/a"])
        assert (load_kwargs["session_id"], load_kwargs["additional_directories"]) == ("sess-9", ["/a", "/b"])
        assert (resumed.roots, loaded.roots) == (("/a",), ("/a", "/b"))

    async def test_a_session_given_back_to_an_agent_that_takes_no_folders_runs_without_them(self) -> None:
        store = MemorySessionStore()
        store.records["chat-1"] = CliSessionRecord("sess-9", _WORKSPACE)
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store).open(
            conn, "chat-1", AgentCapabilities(resume_session=True), None, ["/a", "/b"]
        )

        assert conn.resume_session.await_args.kwargs["additional_directories"] is None
        assert opened.roots == ()

    async def test_a_session_without_folders_is_reopened_with_none_not_an_empty_list(self) -> None:
        store = MemorySessionStore()
        store.records["chat-1"] = CliSessionRecord("sess-9", _WORKSPACE)
        conn = _connection()

        await AgentSessions("agent", _WORKSPACE, store).open(conn, "chat-1", _CAN_RESUME, None, [])

        assert conn.resume_session.await_args.kwargs["additional_directories"] is None


class TestAHeldSession:
    async def test_the_same_folders_keep_the_session_whatever_their_order(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, None)
        conn = _connection()

        first = await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/a", "/b"])
        second = await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/b", "/a"])

        conn.new_session.assert_awaited_once()
        assert (second.agent_session_id, second.notice) == (first.agent_session_id, None)
        assert second.roots == ("/b", "/a")

    async def test_a_changed_set_reopens_the_session_with_the_whole_new_list_and_keeps_the_conversation(self) -> None:
        store = MemorySessionStore()
        sessions = AgentSessions("agent", _WORKSPACE, store)
        conn = _connection()
        first = await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a"])

        second = await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a", "/b"])
        third = await sessions.open(conn, "chat-1", _CAN_RESUME, None, [])

        assert [call.kwargs["additional_directories"] for call in conn.resume_session.await_args_list] == [
            ["/a", "/b"],
            None,
        ]
        conn.new_session.assert_awaited_once()
        assert {first.agent_session_id, second.agent_session_id, third.agent_session_id} == {"sess-1"}
        assert (second.notice, third.notice) == (None, None)
        assert sessions.agent_session("chat-1") == "sess-1"

    async def test_a_refused_reopen_leaves_the_held_session_as_it_was(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, MemorySessionStore())
        conn = _connection()
        first = await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a"])
        conn.resume_session = AsyncMock(side_effect=RequestError(AUTH_REQUIRED_CODE, "authentication required"))

        with pytest.raises(RequestError):
            await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a", "/b"])
        again = await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a"])

        assert (again.agent_session_id, again.notice) == (first.agent_session_id, None)
        assert conn.resume_session.await_count == 1
        assert sessions.agent_session("chat-1") == first.agent_session_id

    async def test_a_folder_the_host_stopped_naming_is_not_kept_by_the_next_turn(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, MemorySessionStore())
        conn = _connection()
        await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a", "/b"])
        await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a"])

        again = await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a"])

        assert conn.resume_session.await_count == 1
        assert again.notice is None

    async def test_an_agent_that_cannot_reopen_a_session_starts_a_new_one_and_says_so(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, None)
        conn = _connection()
        first = await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/a"])

        second = await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/a", "/b"])

        assert conn.new_session.await_count == 2
        assert conn.new_session.await_args.kwargs["additional_directories"] == ["/a", "/b"]
        assert (first.agent_session_id, second.agent_session_id) == ("sess-1", "sess-2")
        assert second.notice is ContinuityStatus.SESSION_EXPIRED
        assert sessions.agent_session("chat-1") == "sess-2"

    async def test_a_session_the_agent_no_longer_has_is_replaced_with_a_notice(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, MemorySessionStore())
        conn = _connection()
        await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a"])
        conn.resume_session = AsyncMock(side_effect=RequestError.resource_not_found("sess-1"))

        second = await sessions.open(conn, "chat-1", _CAN_RESUME, None, ["/a", "/b"])

        assert second.agent_session_id == "sess-2"
        assert second.notice is ContinuityStatus.SESSION_EXPIRED
        assert conn.new_session.await_args.kwargs["additional_directories"] == ["/a", "/b"]

    async def test_folders_an_agent_cannot_take_never_reopen_its_session(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, None)
        conn = _connection()

        await sessions.open(conn, "chat-1", AgentCapabilities(), None, ["/a"])
        again = await sessions.open(conn, "chat-1", AgentCapabilities(), None, ["/a", "/b"])

        conn.new_session.assert_awaited_once()
        assert (again.notice, again.roots) == (None, ())

    async def test_the_agent_process_being_gone_forgets_the_folders_its_sessions_were_opened_with(self) -> None:
        sessions = AgentSessions("agent", _WORKSPACE, None)
        conn = _connection()
        await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/a"])

        sessions.agent_lost()
        reopened = await sessions.open(conn, "chat-1", _TAKES_ROOTS, None, ["/a"])

        assert conn.new_session.await_count == 2
        assert reopened.notice is None
