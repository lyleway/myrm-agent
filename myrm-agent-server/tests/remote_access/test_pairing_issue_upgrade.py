"""Hub list token upgrades to scoped control tokens; the links the issue and refresh endpoints answer with."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.testclient import TestClient

from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
)
from app.remote_access.pairing_links import pairing_fragment
from app.services.chat.chat_service import ChatService
from tests.support.sealed_phone import SealedPhone

_ISSUE = "/api/v1/remote-access/pairing-token"
_REFRESH = f"{_ISSUE}/refresh"


def _data(body: object) -> dict[str, str]:
    assert isinstance(body, dict)
    data = body["data"]
    assert isinstance(data, dict)
    return data


def test_hub_list_pair_mints_scoped_control_token(monkeypatch: pytest.MonkeyPatch, server_client: TestClient) -> None:
    list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    # Only chat existence matters now (running or finished alike).
    monkeypatch.setattr(ChatService, "get_chat_metadata", AsyncMock(return_value=MagicMock()))

    status, body = SealedPhone(server_client).call("POST", _ISSUE, list_token, {"chat_id": "chat-42", "purpose": "mobile_hub"})

    assert status == 200
    scoped_token = _data(body)["token"]
    assert _data(body)["mobilePath"] == f"/mobile/status/chat-42{pairing_fragment(scoped_token)}"
    parsed = parse_pairing_token(scoped_token)
    assert parsed is not None
    assert parsed["chat_id"] == "chat-42"
    assert parsed["purpose"] == MOBILE_HUB_CONTROL_PURPOSE


def test_hub_list_pair_rejects_missing_chat(monkeypatch: pytest.MonkeyPatch, server_client: TestClient) -> None:
    list_token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    # Missing (or trashed — excluded by the repo) chats never mint tokens.
    monkeypatch.setattr(ChatService, "get_chat_metadata", AsyncMock(return_value=None))

    status, _ = SealedPhone(server_client).call("POST", _ISSUE, list_token, {"chat_id": "chat-stale", "purpose": "mobile_hub"})

    assert status == 404


def test_issue_browser_takeover_pairing_token_from_scoped_control_pair(server_client: TestClient) -> None:
    control_token = create_pairing_token(chat_id="chat-42", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    status, body = SealedPhone(server_client).call(
        "POST", _ISSUE, control_token, {"chat_id": "chat-42", "purpose": "browser_takeover"}
    )

    assert status == 200
    takeover_token = _data(body)["token"]
    assert _data(body)["mobilePath"] == f"/mobile/takeover/chat-42{pairing_fragment(takeover_token)}"
    parsed = parse_pairing_token(takeover_token)
    assert parsed is not None
    assert parsed["chat_id"] == "chat-42"
    assert parsed["purpose"] == BROWSER_TAKEOVER_PURPOSE


def test_refresh_browser_takeover_pairing_token_keeps_takeover_mobile_path(server_client: TestClient) -> None:
    token = create_pairing_token(chat_id="chat-42", purpose=BROWSER_TAKEOVER_PURPOSE)

    status, body = SealedPhone(server_client).call("POST", _REFRESH, token)

    assert status == 200
    refreshed = _data(body)["token"]
    assert _data(body)["mobilePath"] == f"/mobile/takeover/chat-42{pairing_fragment(refreshed)}"
