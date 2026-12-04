"""Unit tests: a live node's turn counts as run on its agent only when the stored chat names that agent."""

from __future__ import annotations

import pytest

from tests.support import chrome_live_agent_chat as live

_API = "http://api.test"
_CHAT = "c-1"
_AGENT = "agent-1"


def _serve(monkeypatch: pytest.MonkeyPatch, body: object) -> list[tuple[str, str]]:
    requested: list[tuple[str, str]] = []

    def http_json(method: str, url: str) -> object:
        requested.append((method, url))
        return body

    monkeypatch.setattr(live, "http_json", http_json)
    return requested


def test_a_chat_stored_on_the_nodes_agent_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    requested = _serve(monkeypatch, {"success": True, "data": {"chat": {"id": _CHAT, "agent_id": _AGENT}}})

    live.assert_chat_on_agent(_API, _CHAT, _AGENT)

    assert requested == [("GET", f"{_API}/api/v1/chats/{_CHAT}")]


def test_a_chat_the_page_left_on_the_default_agent_fails_naming_both_agents(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, {"success": True, "data": {"chat": {"id": _CHAT, "agent_id": "builtin-general"}}})

    with pytest.raises(AssertionError, match=r"builtin-general.*agent-1"):
        live.assert_chat_on_agent(_API, _CHAT, _AGENT)


@pytest.mark.parametrize(
    "body",
    [{}, {"data": None}, {"data": {"chat": "none"}}, {"data": {"message_count": 2}}, ["not", "an", "object"]],
    ids=["empty", "no-data", "chat-not-an-object", "no-chat", "body-not-an-object"],
)
def test_a_body_without_the_stored_chat_fails(monkeypatch: pytest.MonkeyPatch, body: object) -> None:
    _serve(monkeypatch, body)

    with pytest.raises(AssertionError, match="no stored detail"):
        live.assert_chat_on_agent(_API, _CHAT, _AGENT)
