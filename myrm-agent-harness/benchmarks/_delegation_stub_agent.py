"""A scripted ACP agent for the delegation benchmark: it answers at once, or keeps a turn open on request.

Run as ``python _delegation_stub_agent.py [--state-file <path>]``. The first word of a prompt picks what it does:

- ``/hold <seconds>``: say ``[pid] <pid>``, then ``tick`` every 50 ms, then ``[held]``; ends early as ``cancelled``;
- ``/silent <seconds>``: say ``[pid] <pid>``, then nothing for that long, then ``[recovered]`` (an agent whose model API
  is unreachable); ends early as ``cancelled``;
- ``/ask``: ask the client for permission to edit a file and say ``[ask] <outcome> <milliseconds the answer took>``;
- ``/history``: say ``[history] <the earlier prompts of the session, joined by "|">``;
- anything else: say ``[echo] <the prompt>``.

``--state-file`` keeps the sessions and their prompts on disk before a prompt runs, so an agent that is started again
(after it was killed, or after the host restarted) gives a conversation back through ``session/load`` with the
interrupted prompt still in it. That is the only continuity the agent advertises.

Every session it opens or gives back reports the session mode ``default``, the one in which it asks the client before it
acts: it is no known agent, so the host's config declares that mode for ``safe`` to hold the agent to it.

[INPUT]
- acp (POS: ACP SDK, optional extra ``acp``)

[OUTPUT]
- StubAgent: the agent; ``python <this file>`` serves it on stdin and stdout

[POS]
The agent side of ``bench_delegation.py``. It has no model, so every millisecond measured against it belongs to the
host's delegation layer, and every fault the benchmark injects happens at a moment the script chose.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import cast

import acp
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    ImageContentBlock,
    InitializeResponse,
    LoadSessionResponse,
    NewSessionResponse,
    PermissionOption,
    PromptResponse,
    SessionMode,
    SessionModeState,
    TextContentBlock,
    ToolCallUpdate,
    UserMessageChunk,
)

_TICK_SECONDS = 0.05
_ASK_MODE = "default"
_MODES = SessionModeState(current_mode_id=_ASK_MODE, available_modes=[SessionMode(id=_ASK_MODE, name="Default")])
_OPTIONS = [
    PermissionOption(option_id="allow-once", name="Allow once", kind="allow_once"),
    PermissionOption(option_id="reject-once", name="Reject once", kind="reject_once"),
]


def _state_path() -> Path | None:
    args = sys.argv[1:]
    return Path(args[args.index("--state-file") + 1]) if "--state-file" in args else None


class StubAgent:
    """Answers the prompts of the script above; one conversation per session, kept in memory and in the state file."""

    def __init__(self) -> None:
        self._conn: acp.Client | None = None
        self._state = _state_path()
        self._history: dict[str, list[str]] = {}
        # Set by ``session/cancel``: the prompt of that session that is waiting out its time ends at once.
        self._cancel: dict[str, asyncio.Event] = {}
        if self._state is not None and self._state.exists():
            self._history = json.loads(self._state.read_text())

    def on_connect(self, conn: acp.Client) -> None:
        self._conn = conn

    @property
    def _client(self) -> acp.Client:
        assert self._conn is not None, "the agent is not connected to a client"
        return self._conn

    async def initialize(self, protocol_version: int, **_: object) -> InitializeResponse:
        return InitializeResponse(
            protocol_version=protocol_version, agent_capabilities=AgentCapabilities(load_session=True)
        )

    async def new_session(self, cwd: str, **_: object) -> NewSessionResponse:
        session_id = str(uuid.uuid4())
        self._history[session_id] = []
        self._persist()
        return NewSessionResponse(session_id=session_id, modes=_MODES)

    async def load_session(self, cwd: str, session_id: str, **_: object) -> LoadSessionResponse:
        if session_id not in self._history:
            raise acp.RequestError.resource_not_found(session_id)
        # A real agent replays the conversation to the client before it answers.
        for earlier in self._history[session_id]:
            await self._say(session_id, earlier, user=True)
            await self._say(session_id, f"[echo] {earlier}")
        return LoadSessionResponse(modes=_MODES)

    async def cancel(self, session_id: str, **_: object) -> None:
        self._cancel.setdefault(session_id, asyncio.Event()).set()

    async def prompt(
        self, prompt: list[TextContentBlock | ImageContentBlock], session_id: str, **_: object
    ) -> PromptResponse:
        text = " ".join(block.text for block in prompt if isinstance(block, TextContentBlock))
        earlier = list(self._history[session_id])
        self._history[session_id].append(text)
        self._persist()
        cancelled = self._cancel[session_id] = asyncio.Event()
        reply = await self._answer(session_id, text, earlier, cancelled)
        await self._say(session_id, reply)
        return PromptResponse(stop_reason="cancelled" if cancelled.is_set() else "end_turn")

    async def _answer(self, session_id: str, text: str, earlier: list[str], cancelled: asyncio.Event) -> str:
        verb, _, rest = text.partition(" ")
        if verb == "/hold":
            await self._say(session_id, f"[pid] {os.getpid()}")
            deadline = time.monotonic() + float(rest)
            while time.monotonic() < deadline and not cancelled.is_set():
                await self._say(session_id, "tick")
                await self._wait(cancelled, _TICK_SECONDS)
            return "[held]"
        if verb == "/silent":
            await self._say(session_id, f"[pid] {os.getpid()}")
            await self._wait(cancelled, float(rest))
            return "[recovered]"
        if verb == "/ask":
            return await self._ask(session_id)
        if verb == "/history":
            return f"[history] {'|'.join(earlier)}"
        return f"[echo] {text}"

    async def _ask(self, session_id: str) -> str:
        tool_call = ToolCallUpdate(tool_call_id="ask-1", kind="edit", title="Edit demo.txt")
        asked = time.perf_counter()
        response = await self._client.request_permission(session_id=session_id, tool_call=tool_call, options=_OPTIONS)
        milliseconds = (time.perf_counter() - asked) * 1000
        return f"[ask] {response.outcome.outcome} {milliseconds:.3f}"

    @staticmethod
    async def _wait(cancelled: asyncio.Event, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(cancelled.wait(), timeout=seconds)

    async def _say(self, session_id: str, text: str, *, user: bool = False) -> None:
        block = TextContentBlock(text=text)
        update = UserMessageChunk(content=block) if user else AgentMessageChunk(content=block)
        await self._client.session_update(session_id=session_id, update=update)

    def _persist(self) -> None:
        if self._state is not None:
            self._state.write_text(json.dumps(self._history))


if __name__ == "__main__":
    # The stub implements what a host asks of a minimal agent; the SDK answers any other request with method-not-found.
    asyncio.run(acp.run_agent(cast(acp.Agent, StubAgent())))
