"""Waits for a live model turn that changes files to end and reports what the model did.

[INPUT]
- tests.support.chrome_revert_live_page (POS: the page's account of the turn)

[OUTPUT]
- TurnEnd: the file tool calls the chat has made and the last reply
- wait_turn_end(): returns when the turn is complete; fails at once when the model never starts or the stream stops short

[POS]
Used by tests/support/chrome_revert_live.py and tests/support/chrome_rewind_files_live.py.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import fetch_chat_messages  # noqa: E402

from tests.support.chrome_revert_live_page import TURN_JS, evaluate  # noqa: E402
from tests.support.e2e_runtime_guard import heartbeat_once  # noqa: E402

_FILE_TOOLS = ("file_write_tool", "file_edit_tool")
# The turn gets this long to make its first file tool call; a model that has not started by then will not.
_FIRST_CALL_SECONDS = 120.0
# A stream that has stopped this long without the turn being complete will not resume.
_IDLE_SECONDS = 15.0
_POLL_SECONDS = 1.5


@dataclass(frozen=True)
class TurnEnd:
    file_tool_calls: int
    reply: str


def _stored_turn(chat_id: str, *, api_url: str) -> TurnEnd:
    """The file tool calls recorded on the chat's assistant messages, and the last assistant reply.

    Only tool-call records in progressSteps count: the model often names a tool in its reply without calling it.
    """
    calls: set[str] = set()
    reply = ""
    for message_index, msg in enumerate(fetch_chat_messages(chat_id, api_url=api_url)):
        if not isinstance(msg, dict):
            continue
        metadata = msg.get("metadata")
        steps = msg.get("progressSteps") or (metadata.get("progressSteps") if isinstance(metadata, dict) else None)
        for step_index, step in enumerate(steps or []):
            if isinstance(step, dict) and str(step.get("step_key") or step.get("tool_name") or "").startswith(_FILE_TOOLS):
                calls.add(str(step.get("tool_call_id") or f"{message_index}-{step_index}"))
        if msg.get("role") == "assistant":
            reply = str(msg.get("content") or "")
    return TurnEnd(len(calls), reply)


async def wait_turn_end(
    chat: McpChatSession,
    chat_id: str,
    *,
    api_url: str,
    done_token: str,
    file_tool_calls: int,
    trace: Callable[[str, str], None],
    calls_before: int = 0,
    timeout_sec: float = 180.0,
) -> TurnEnd:
    """Waits until the chat has made ``file_tool_calls`` file tool calls in all and the turn is over: the stored reply names ``done_token``,
    or the stream stopped. ``calls_before`` is what the chat's earlier turns made; the turn itself must add a call within the first-call window.
    """
    started = time.monotonic()
    deadline = started + timeout_sec
    no_call_since = started
    last_trace = 0.0
    idle_since: float | None = None
    seen_streaming = False
    stored = TurnEnd(0, "")
    ui: dict[str, object] = {}
    trace("wait_turn_start", f"timeout={timeout_sec}s")
    while time.monotonic() < deadline:
        heartbeat_once()
        stored = _stored_turn(chat_id, api_url=api_url)
        if stored.file_tool_calls > calls_before:
            no_call_since = time.monotonic()
        elif time.monotonic() - no_call_since > _FIRST_CALL_SECONDS:
            raise AssertionError(
                f"the model made no file tool call within {_FIRST_CALL_SECONDS:.0f}s: assistant={stored.reply[:400]!r}; "
                f"isStreaming={ui.get('isStreaming')!r}"
            )
        calls_made = stored.file_tool_calls >= file_tool_calls
        if calls_made and done_token in stored.reply.upper():
            return stored

        ui = await evaluate(chat, TURN_JS)
        streaming = ui.get("isStreaming") is True
        seen_streaming = seen_streaming or streaming
        if time.monotonic() - last_trace >= 10.0:
            last_trace = time.monotonic()
            trace("turn_poll", f"stream={streaming} calls={stored.file_tool_calls} sample={str(ui.get('sample'))[:120]!r}")
        # Streaming has to have been seen first: before the stream starts the page reports it as not streaming too.
        stopped = seen_streaming and not streaming and int(ui.get("userCount") or 0) >= 1
        if stopped and calls_made:
            return TurnEnd(stored.file_tool_calls, str(ui.get("sample") or stored.reply))
        idle_since = (idle_since or time.monotonic()) if stopped else None
        if idle_since is not None and time.monotonic() - idle_since > _IDLE_SECONDS:
            raise AssertionError(
                f"the stream stopped with {stored.file_tool_calls} of {file_tool_calls} file tool call(s): "
                f"assistant={stored.reply[:400]!r}; last_ui={ui.get('sample', '')!r}"
            )
        await asyncio.sleep(_POLL_SECONDS)
    raise AssertionError(
        f"the turn did not end in {timeout_sec:.0f}s: calls={stored.file_tool_calls}; assistant={stored.reply[:400]!r}; "
        f"last_ui={ui.get('sample', '')!r}; isStreaming={ui.get('isStreaming')!r}"
    )
