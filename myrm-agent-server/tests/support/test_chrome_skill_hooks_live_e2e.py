"""Unit tests: the chat a live E2E probe opens carries the subagent types its test hands it, and only those."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from tests.support import chrome_skill_hooks_live_e2e as live
from tests.support.e2e_runtime_guard import E2EResourceLedger

_CREATE_URL = "http://api.test/api/v1/chats/"
_LOG_OFFSET = 7


class _Ledger:
    """Records what the probe registers for clean-up."""

    def __init__(self) -> None:
        self.registered: list[tuple[str, str]] = []

    def register(self, kind: str, resource_id: str) -> None:
        self.registered.append((kind, resource_id))


def _ledger() -> tuple[_Ledger, E2EResourceLedger]:
    ledger = _Ledger()
    return ledger, cast(E2EResourceLedger, ledger)


def _serve(monkeypatch: pytest.MonkeyPatch, answer: dict[str, object]) -> list[dict[str, object]]:
    """Answer every chat-create request with ``answer``; returns the bodies the helper sent."""
    bodies: list[dict[str, object]] = []

    def http_json(method: str, url: str, *, body: dict[str, object]) -> dict[str, object]:
        assert (method, url) == ("POST", _CREATE_URL)
        bodies.append(body)
        return answer

    monkeypatch.setattr(live, "http_json", http_json)
    monkeypatch.setattr(live, "get_e2e_api_url", lambda: "http://api.test")
    monkeypatch.setattr(live, "snapshot_backend_log_offset", lambda api_url: _LOG_OFFSET)
    return bodies


def test_a_chat_without_subagent_types_sends_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = _serve(monkeypatch, {"success": True})
    recorded, ledger = _ledger()

    probe = live.new_agent_chat(tmp_path, ledger, "plain", "agent-1")

    (body,) = bodies
    assert body["agent_id"] == "agent-1"
    assert body["action_mode"] == "agent"
    assert body["chat_id"] == probe.chat_id
    assert "ephemeral_subagents" not in body
    assert probe.chat_id.startswith("plain")
    assert (probe.agent_id, probe.skill_name, probe.log_offset) == ("agent-1", "", _LOG_OFFSET)
    assert recorded.registered == [("chat", probe.chat_id)]


def test_a_chat_carries_the_subagent_types_its_test_hands_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = _serve(monkeypatch, {"success": True})
    types = {"chore_worker": {"system_prompt": "Reply with the chore's marker.", "tools": []}}

    live.new_agent_chat(tmp_path, _ledger()[1], "typed", "agent-1", ephemeral_subagents=types)

    (body,) = bodies
    assert body["ephemeral_subagents"] == types
    # The chat gets its own copy: a test that edits its mapping afterwards does not change what was sent.
    assert body["ephemeral_subagents"] is not types


def test_an_empty_set_of_subagent_types_sends_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = _serve(monkeypatch, {"success": True})

    live.new_agent_chat(tmp_path, _ledger()[1], "empty", "agent-1", ephemeral_subagents={})

    assert "ephemeral_subagents" not in bodies[0]


def test_a_refused_chat_fails_the_probe_and_registers_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, {"success": False})
    recorded, ledger = _ledger()

    with pytest.raises(AssertionError):
        live.new_agent_chat(tmp_path, ledger, "refused", "agent-1")

    assert recorded.registered == []
