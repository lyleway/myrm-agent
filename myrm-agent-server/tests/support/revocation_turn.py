"""The turn side of the credential-revocation E2E: read a turn's stream as a browser does, and read what the server stored of it.

A turn runs on the server and its words are stored whether or not a browser is still reading: the test reads the stream until the
server ends it, runs one action at the first words of the answer, and then asks the server what it kept.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from tests.support.e2e_runtime_guard import heartbeat_once

_TURN_WAIT_SEC = 300.0
_STREAM_READ_TIMEOUT_SEC = 120.0
_HEARTBEAT_EVERY_SEC = 5.0


@dataclass(frozen=True)
class StreamedTurn:
    """What the browser read of a turn's stream before it ended; times are seconds since the request was sent."""

    text: str
    errors: list[dict[str, object]]
    ended_by: str
    first_words_at: float | None
    action_took: float
    last_words_at: float | None
    ended_at: float


def stream_turn(
    browser: httpx.Client, api_url: str, request: dict[str, object], on_first_words: Callable[[], None]
) -> StreamedTurn:
    """Read the stream of a turn as the browser does; `on_first_words` runs once, when the first words of the answer arrive."""
    words: list[str] = []
    errors: list[dict[str, object]] = []
    started = time.monotonic()
    first_words_at: float | None = None
    last_words_at: float | None = None
    action_took = 0.0
    ended_by = "end of stream"
    last_heartbeat = started
    try:
        with browser.stream(
            "POST",
            f"{api_url}/api/v1/agents/agent-stream",
            json=request,
            timeout=httpx.Timeout(_TURN_WAIT_SEC, read=_STREAM_READ_TIMEOUT_SEC),
        ) as response:
            assert response.status_code == 200, f"the turn was refused with {response.status_code}"
            for line in response.iter_lines():
                if time.monotonic() - last_heartbeat > _HEARTBEAT_EVERY_SEC:
                    heartbeat_once()
                    last_heartbeat = time.monotonic()
                if not line.startswith("data: "):
                    continue
                try:
                    event = json.loads(line[6:])
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "error":
                    errors.append(event)
                data = event.get("data")
                if event.get("type") == "message" and isinstance(data, str) and data:
                    words.append(data)
                    last_words_at = time.monotonic() - started
                    if first_words_at is None:
                        first_words_at = last_words_at
                        before = time.monotonic()
                        on_first_words()
                        action_took = time.monotonic() - before
    except (httpx.RemoteProtocolError, httpx.ReadError) as exc:
        ended_by = type(exc).__name__
    return StreamedTurn("".join(words), errors, ended_by, first_words_at, action_took, last_words_at, time.monotonic() - started)


def wait_until_turn_has_ended(admin: httpx.Client, api_url: str, chat_id: str) -> bool:
    """Wait for the server to report no running turn for the chat; returns whether the turn was seen still running."""
    deadline = time.monotonic() + _TURN_WAIT_SEC
    seen_running = False
    while True:
        heartbeat_once()
        state = admin.get(f"{api_url}/api/v1/agents/chat/{chat_id}/turn-state", timeout=30.0)
        assert state.status_code == 200, state.text
        if not state.json()["data"]["running"]:
            return seen_running
        seen_running = True
        assert time.monotonic() < deadline, f"the turn was still running after {_TURN_WAIT_SEC:.0f}s"
        time.sleep(2.0)


def _words_of(content: object) -> str:
    """A stored message's words: plain text, or the text blocks of a message that is stored as a list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        blocks = [block.get("text") for block in content if isinstance(block, dict)]
        return "\n".join(text for text in blocks if isinstance(text, str))
    return ""


def stored_answer(admin: httpx.Client, api_url: str, chat_id: str) -> tuple[object, str]:
    """The completion status and the words of the chat's last stored assistant message."""
    stored = admin.get(f"{api_url}/api/v1/chats/{chat_id}/messages", timeout=30.0)
    assert stored.status_code == 200, stored.text
    answers = [m for m in stored.json()["data"]["messages"] if isinstance(m, dict) and m.get("role") == "assistant"]
    assert answers, f"the chat stores no answer: {stored.text[:400]}"
    metadata = answers[-1].get("metadata")
    status = metadata.get("completionStatus") if isinstance(metadata, dict) else None
    return status, _words_of(answers[-1].get("content") or answers[-1].get("message"))
