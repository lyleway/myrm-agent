"""The startup text an adapter reports for a session it creates is read from that session's response, so the turn knows
which message is the startup banner before it reads any message. A session given back reports none."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AgentSessions
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord
from tests.toolkits.acp.host_paths import absolute

from ._fakes import MemorySessionStore

_WORKSPACE = absolute("tmp", "ws")
_ACCOUNT = absolute("accounts", "work")
_CAN_RESUME = AgentCapabilities(resume_session=True)


def _connection(field_meta: object) -> MagicMock:
    conn = MagicMock()
    conn.new_session = AsyncMock(return_value=MagicMock(session_id="sess-1", modes=None, field_meta=field_meta))
    conn.resume_session = AsyncMock(return_value=MagicMock(modes=None, field_meta=field_meta))
    return conn


class TestTheStartupTextOfANewSession:
    async def test_is_the_text_the_adapter_reports_under_its_own_key(self) -> None:
        conn = _connection({"piAcp": {"startupInfo": "pi 1.12.0"}})

        opened = await AgentSessions("agent", _WORKSPACE, MemorySessionStore()).open(conn, "chat-1", _CAN_RESUME, None)

        assert opened.startup_info == "pi 1.12.0"

    @pytest.mark.parametrize(
        "field_meta",
        [None, {}, {"piAcp": None}, {"piAcp": {"startupInfo": None}}, {"piAcp": {"startupInfo": ""}}],
    )
    async def test_is_none_when_the_adapter_reports_no_text(self, field_meta: object) -> None:
        conn = _connection(field_meta)

        opened = await AgentSessions("agent", _WORKSPACE, MemorySessionStore()).open(conn, "chat-1", _CAN_RESUME, None)

        assert opened.startup_info is None

    async def test_a_session_given_back_is_none_even_if_the_adapter_reports_text(self) -> None:
        store = MemorySessionStore()
        store.records["chat-1"] = CliSessionRecord("sess-9", _WORKSPACE)
        conn = _connection({"piAcp": {"startupInfo": "pi 1.12.0"}})

        opened = await AgentSessions("agent", _WORKSPACE, store, account=_ACCOUNT).open(
            conn, "chat-1", _CAN_RESUME, None
        )

        assert (opened.agent_session_id, opened.startup_info) == ("sess-9", None)
