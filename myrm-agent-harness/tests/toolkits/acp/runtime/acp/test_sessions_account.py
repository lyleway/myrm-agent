"""A conversation continues only under the account that created it. An agent whose adapter index every account shares
gives back no conversation that names no account, since the id alone does not say whose it is."""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AgentSessions
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord
from tests.toolkits.acp.host_paths import absolute

from ._fakes import MemorySessionStore

_WORKSPACE = absolute("tmp", "ws")
_ACCOUNT = absolute("accounts", "work")
_OTHER_ACCOUNT = absolute("accounts", "personal")
_CAN_RESUME = AgentCapabilities(resume_session=True)


def _connection() -> MagicMock:
    conn = MagicMock()
    conn.new_session = AsyncMock(side_effect=[MagicMock(session_id=f"sess-{n}", modes=None) for n in range(1, 5)])
    conn.resume_session = AsyncMock(return_value=MagicMock(modes=None))
    return conn


def _store_with(record: CliSessionRecord) -> MemorySessionStore:
    store = MemorySessionStore()
    store.records["chat-1"] = record
    return store


class TestTheAccountARecordNames:
    async def test_a_new_session_is_recorded_under_the_account_it_was_created_in(self) -> None:
        store = MemorySessionStore()

        await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT).open(
            _connection(), "chat-1", _CAN_RESUME, None
        )

        assert store.records["chat-1"] == CliSessionRecord("sess-1", _WORKSPACE, os.path.realpath(_ACCOUNT))

    async def test_a_record_of_the_same_account_is_given_back(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", _WORKSPACE, os.path.realpath(_ACCOUNT)))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        assert (conn.resume_session.await_args.kwargs["session_id"], opened.notice) == ("sess-9", None)

    async def test_a_record_of_another_account_is_not_given_back_and_the_session_starts_new(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", _WORKSPACE, os.path.realpath(_OTHER_ACCOUNT)))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        conn.resume_session.assert_not_awaited()
        assert (opened.agent_session_id, opened.notice) == ("sess-1", ContinuityStatus.SESSION_EXPIRED)
        assert store.records["chat-1"].account == os.path.realpath(_ACCOUNT)

    async def test_an_account_that_changed_is_reported_before_a_folder_that_changed(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", absolute("elsewhere"), os.path.realpath(_OTHER_ACCOUNT)))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        assert opened.notice is ContinuityStatus.SESSION_EXPIRED

    async def test_the_same_home_spelled_with_a_redundant_component_is_the_same_account(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", _WORKSPACE, os.path.realpath(_ACCOUNT)))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT + os.sep + "." + os.sep).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        assert (conn.resume_session.await_args.kwargs["session_id"], opened.notice) == ("sess-9", None)

    async def test_an_account_that_is_not_an_absolute_path_is_refused(self) -> None:
        with pytest.raises(ValueError, match="An account home must be an absolute path"):
            AgentSessions("agent", _WORKSPACE, None, account="accounts/work")


class TestARecordThatNamesNoAccount:
    async def test_is_given_back_to_an_agent_whose_sessions_are_not_shared_by_accounts(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", _WORKSPACE))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        assert (conn.resume_session.await_args.kwargs["session_id"], opened.notice) == ("sess-9", None)

    async def test_is_not_given_back_by_a_bridged_agent_and_the_session_starts_new(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", _WORKSPACE))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT, bridge_state=True).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        conn.resume_session.assert_not_awaited()
        assert (opened.agent_session_id, opened.notice) == ("sess-1", ContinuityStatus.SESSION_EXPIRED)

    async def test_a_bridged_agent_gives_back_a_record_of_its_own_account(self) -> None:
        store = _store_with(CliSessionRecord("sess-9", _WORKSPACE, os.path.realpath(_ACCOUNT)))
        conn = _connection()

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT, bridge_state=True).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        assert (conn.resume_session.await_args.kwargs["session_id"], opened.notice) == ("sess-9", None)
