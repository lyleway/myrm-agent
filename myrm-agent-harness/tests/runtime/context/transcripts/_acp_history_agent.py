"""A stand-in ACP agent that lists the sessions of a scenario and replays their history when one is loaded.

Run as ``python _acp_history_agent.py <scenario.json>``. What a real agent lists and replays (qwen's own replay is the
fixture of ``test_acp_history``) is covered by ``tests/toolkits/acp/runtime/acp/test_real_acp_sessions.py``; this stands in for what a real one cannot be made
to do on demand: page a list, ask for a login, not know a session.

Scenario keys:
  list          advertise ``sessionCapabilities.list`` (default true)
  load          advertise ``loadSession`` (default true)
  login         every ``session/list`` and ``session/load`` is answered with ``auth_required``
  page_size     how many sessions a page of the list holds (default: all)
  sessions      [{"id", "cwd", "title", "updated_at", "history"}]; ``history`` is the list of ``session/update`` payloads
                that loading the session replays, each in the form it travels in
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import acp
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentThoughtChunk,
    InitializeResponse,
    ListSessionsResponse,
    LoadSessionResponse,
    SessionCapabilities,
    SessionInfo,
    SessionListCapabilities,
    ToolCallProgress,
    ToolCallStart,
    UserMessageChunk,
)

SCENARIO = json.loads(Path(sys.argv[1]).read_text())
UPDATES = {
    "user_message_chunk": UserMessageChunk,
    "agent_message_chunk": AgentMessageChunk,
    "agent_thought_chunk": AgentThoughtChunk,
    "tool_call": ToolCallStart,
    "tool_call_update": ToolCallProgress,
}


class HistoryAgent:
    def __init__(self) -> None:
        self._conn: acp.Client | None = None

    def on_connect(self, conn: acp.Client) -> None:
        self._conn = conn

    async def initialize(self, protocol_version: int, **kwargs: Any) -> InitializeResponse:
        listing = SessionListCapabilities() if SCENARIO.get("list", True) else None
        return InitializeResponse(
            protocol_version=protocol_version,
            agent_capabilities=AgentCapabilities(
                load_session=SCENARIO.get("load", True), session_capabilities=SessionCapabilities(list=listing)
            ),
        )

    def _sessions(self, cwd: str | None) -> list[dict[str, Any]]:
        if SCENARIO.get("login"):
            raise acp.RequestError.auth_required()
        return [entry for entry in SCENARIO["sessions"] if cwd is None or entry["cwd"] == cwd]

    async def list_sessions(
        self, cwd: str | None = None, cursor: str | None = None, **kwargs: Any
    ) -> ListSessionsResponse:
        entries = self._sessions(cwd)
        size = SCENARIO.get("page_size") or len(entries) or 1
        start = int(cursor or 0)
        page = entries[start : start + size]
        infos = [
            SessionInfo(
                session_id=entry["id"], cwd=entry["cwd"], title=entry.get("title"), updated_at=entry.get("updated_at")
            )
            for entry in page
        ]
        return ListSessionsResponse(
            sessions=infos, next_cursor=str(start + size) if start + size < len(entries) else None
        )

    async def load_session(self, cwd: str, session_id: str, **kwargs: Any) -> LoadSessionResponse:
        found = next((entry for entry in self._sessions(cwd) if entry["id"] == session_id), None)
        if found is None:
            raise acp.RequestError.resource_not_found(session_id)
        assert self._conn is not None
        for payload in found["history"]:
            await self._conn.session_update(
                session_id=session_id, update=UPDATES[payload["sessionUpdate"]].model_validate(payload)
            )
        return LoadSessionResponse()

    async def new_session(self, **kwargs: Any) -> None:
        raise acp.RequestError.method_not_found("session/new")

    async def prompt(self, **kwargs: Any) -> None:
        raise acp.RequestError.method_not_found("session/prompt")

    async def cancel(self, **kwargs: Any) -> None:
        return None

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return {}

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None


if __name__ == "__main__":
    asyncio.run(acp.run_agent(HistoryAgent()))
