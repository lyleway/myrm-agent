"""Waits for a live model turn that changes files to end and reports what the model did.

[INPUT]
- cdp_chat.mcp_ui::McpChatSession (POS: Chat UI session backed by the Chrome DevTools MCP mux owner model)
- cdp_chat.support::fetch_chat_messages (POS: Stable import surface of the E2E chat helpers)
- tests.support.chrome_revert_live_page::APPROVE_PARKED_JS, TURN_JS, evaluate (POS: Page scripts of the live revert and rewind flows)
- tests.support.e2e_runtime_guard::heartbeat_once (POS: LIVE Chrome E2E runtime guard)

[OUTPUT]
- TurnEnd: the file write and edit tool calls the chat has made (a read is not counted), the last reply and the Approve presses the turn
  needed
- wait_turn_end(): returns when the turn is complete; fails at once when the model never starts or the stream stops short; presses
  Approve on the cards a HITL-parked turn waits behind when asked to

[POS]
Turn waiter of the live revert and rewind flows. It returns when the model's turn is complete, counted from the file write and edit
calls the chat has stored, and fails at once when the model never starts or the stream stops short.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import fetch_chat_messages  # noqa: E402

from tests.support.chrome_revert_live_page import APPROVE_PARKED_JS, TURN_JS, evaluate  # noqa: E402
from tests.support.e2e_runtime_guard import heartbeat_once  # noqa: E402

_FILE_TOOLS = ("file_write_tool", "file_edit_tool")
# The turn gets this long to make its first file tool call; a model that has not started by then will not.
_FIRST_CALL_SECONDS = 120.0
# A stream that has stopped this long without the turn being complete will not resume.
_IDLE_SECONDS = 15.0
# What a turn gets to end in; one that asks before each file change runs once more after every press.
_TURN_SECONDS = 180.0
_TURN_SECONDS_WITH_APPROVALS = 300.0
_POLL_SECONDS = 1.5


@dataclass(frozen=True)
class TurnEnd:
    file_tool_calls: int
    reply: str
    # Presses of Approve the turn needed: one for each run that parked behind a card.
    approvals: int = 0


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


def _count_of(value: object) -> int:
    """A count the page reported; one it left out or sent as something else is zero."""
    return int(value) if isinstance(value, (int, float)) else 0


async def _approve_parked_card(chat: McpChatSession, trace: Callable[[str, str], None]) -> tuple[bool, bool]:
    """Presses Approve on the card a parked run waits behind; returns whether it pressed and whether a card is on screen.

    The card stays in the queue until the run its press resumes has ended, so a card on screen means the turn is not over.
    """
    parked = await evaluate(chat, APPROVE_PARKED_JS)
    pressed = parked.get("approved") is True
    if pressed:
        trace("approved", f"queue={parked.get('queueLen')} label={parked.get('label')!r}")
    return pressed, _count_of(parked.get("queueLen")) > 0


async def wait_turn_end(
    chat: McpChatSession,
    chat_id: str,
    *,
    api_url: str,
    done_token: str,
    file_tool_calls: int,
    trace: Callable[[str, str], None],
    approve_parked: bool = False,
    timeout_sec: float | None = None,
) -> TurnEnd:
    """Waits until the chat has made ``file_tool_calls`` file tool calls and the turn is over: the stored reply names ``done_token``,
    or the stream stopped. The model must make its first file tool call within the first-call window.

    ``approve_parked`` is for a turn that asks the user before it changes a file: every poll presses Approve on the card the run is
    parked behind. While a card is on screen the model counts as having started and the turn is neither over nor stopped.
    """
    if timeout_sec is None:
        timeout_sec = _TURN_SECONDS_WITH_APPROVALS if approve_parked else _TURN_SECONDS
    started = time.monotonic()
    deadline = started + timeout_sec
    no_call_since = started
    last_trace = 0.0
    idle_since: float | None = None
    seen_streaming = False
    approvals = 0
    stored = TurnEnd(0, "")
    ui: dict[str, object] = {}
    trace("wait_turn_start", f"timeout={timeout_sec}s")
    while time.monotonic() < deadline:
        heartbeat_once()
        card_pending = False
        if approve_parked:
            # The card is read after the stream: a run puts its card in the queue before its stream ends, so a stream seen as over has
            # its card in view.
            ui = await evaluate(chat, TURN_JS)
            pressed, card_pending = await _approve_parked_card(chat, trace)
            approvals += pressed
        stored = _stored_turn(chat_id, api_url=api_url)
        if stored.file_tool_calls or card_pending:
            no_call_since = time.monotonic()
        elif time.monotonic() - no_call_since > _FIRST_CALL_SECONDS:
            raise AssertionError(
                f"the model made no file tool call within {_FIRST_CALL_SECONDS:.0f}s: assistant={stored.reply[:400]!r}; "
                f"isStreaming={ui.get('isStreaming')!r}"
            )
        calls_made = stored.file_tool_calls >= file_tool_calls
        if calls_made and not card_pending and done_token in stored.reply.upper():
            return replace(stored, approvals=approvals)

        # A turn without cards is followed through its stored rows alone while they are complete: a page that was reset after the
        # send cannot fail it, so the page is read only once the rows leave the turn open.
        if not approve_parked:
            ui = await evaluate(chat, TURN_JS)
        streaming = ui.get("isStreaming") is True
        seen_streaming = seen_streaming or streaming
        if time.monotonic() - last_trace >= 10.0:
            last_trace = time.monotonic()
            trace(
                "turn_poll",
                f"stream={streaming} card={card_pending} calls={stored.file_tool_calls} sample={str(ui.get('sample'))[:120]!r}",
            )
        # Streaming has to have been seen first: before the stream starts the page reports it as not streaming too.
        stopped = seen_streaming and not streaming and not card_pending and _count_of(ui.get("userCount")) >= 1
        if stopped and calls_made:
            return TurnEnd(stored.file_tool_calls, str(ui.get("sample") or stored.reply), approvals)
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
