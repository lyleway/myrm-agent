"""Unit tests: the wait for the closing reply of a run that must never park behind an approval card."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import cast

import pytest

from tests.support import chrome_skill_hooks_approval as approval
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage
from tests.support.chrome_skill_hooks_live_e2e import SkillChat

_PAGE = cast(McpPage, object())
_PROBE = cast(SkillChat, SimpleNamespace(chat_id="chat-1"))
# What a model says after its tool call was refused: its own words, none of them the harness's completion token.
_REFUSAL = "The wiki ingest was denied by the security policy. Here are some options: copy the file somewhere allowed."


class _Client:
    """Answers the page's approval-queue length with a fixed number."""

    def __init__(self, queued: int) -> None:
        self._queued = queued

    def evaluate(self, page: object, expression: str, *, timeout_sec: float) -> int:
        return self._queued


def _assistant(content: str, *, status: str | None) -> dict[str, object]:
    metadata: dict[str, object] = {} if status is None else {"completionStatus": status}
    return {"role": "assistant", "content": content, "metadata": metadata}


def _wait(
    monkeypatch: pytest.MonkeyPatch,
    messages: list[dict[str, object]],
    *,
    queued: int = 0,
    timeout_sec: float = 240.0,
) -> str:
    monkeypatch.setattr(approval, "get_e2e_api_url", lambda: "http://api.test")
    monkeypatch.setattr(approval, "stored_messages", lambda chat_id, api_url: messages)
    monkeypatch.setattr(approval, "transcript_text", lambda chat_id, api_url: "stored transcript")
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    return approval.wait_for_reply_without_card(cast(ChromeMcpClient, _Client(queued)), _PAGE, _PROBE, timeout_sec=timeout_sec)


def test_a_complete_reply_ends_the_wait_whatever_its_wording(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: list[dict[str, object]] = [
        {"role": "user", "content": "add it", "metadata": {}},
        _assistant(_REFUSAL, status="complete"),
    ]

    assert _wait(monkeypatch, messages) == _REFUSAL


def test_the_newest_complete_reply_is_the_one_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    messages = [_assistant("first", status="complete"), _assistant(_REFUSAL, status="complete")]

    assert _wait(monkeypatch, messages) == _REFUSAL


def test_a_card_in_the_queue_fails_the_wait_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(AssertionError, match="parked behind an approval card"):
        _wait(monkeypatch, [_assistant(_REFUSAL, status="complete")], queued=1)


def test_a_reply_still_streaming_is_not_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(pytest.fail.Exception, match="stored transcript"):
        _wait(monkeypatch, [_assistant("partial", status=None)], timeout_sec=0.2)
