"""WeChat QR login lazily registers the default channel before starting login."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.channels import wechat as wechat_module
from app.channels.protocols import LoginEvent, LoginMethod, LoginState, LoginStatus
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="channels_local")


@asynccontextmanager
async def _noop_lifespan(_app: object):
    yield


@pytest.fixture
def client():
    original_lifespan = app.router.lifespan_context
    app.router.lifespan_context = _noop_lifespan
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.router.lifespan_context = original_lifespan
    wechat_module._login_tasks.clear()


class _FakeWeChatChannel:
    supported_login_methods = [LoginMethod.QR_CODE]

    def __init__(self) -> None:
        self.stop = AsyncMock()

    async def start_login(self, method: LoginMethod) -> AsyncIterator[LoginEvent]:
        yield LoginEvent(
            timestamp=0.0,
            state=LoginState(
                status=LoginStatus.WAITING_USER_ACTION,
                method=method,
                qr_code_base64="ZmFrZQ==",
            ),
            channel_name="wechat",
        )


def test_default_wechat_login_hot_registers_channel_and_returns_qr(client: TestClient) -> None:
    channels: dict[str, object] = {}
    channel = _FakeWeChatChannel()
    gateway = MagicMock()
    gateway.bus.get_channel.side_effect = channels.get

    async def register(name: str) -> bool:
        assert name == "wechat"
        channels[name] = channel
        return True

    with (
        patch("app.core.channel_bridge.channel_gateway", gateway),
        patch("app.services.channels.sdk_registration.hot_register_channel", new=AsyncMock(side_effect=register)) as hot,
    ):
        response = client.post("/api/v1/channels/manage/wechat/login")

    assert response.status_code == 200
    assert response.json() == {"status": "qr_ready", "qr_code": "data:image/png;base64,ZmFrZQ=="}
    hot.assert_awaited_once_with("wechat")
    channel.stop.assert_awaited_once()
    for _ in range(50):
        if "wechat" not in wechat_module._login_tasks:
            break
        time.sleep(0.02)


def test_unknown_instance_login_stays_404_without_hot_registration(client: TestClient) -> None:
    gateway = MagicMock()
    gateway.bus.get_channel.return_value = None
    with (
        patch("app.core.channel_bridge.channel_gateway", gateway),
        patch("app.services.channels.sdk_registration.hot_register_channel", new=AsyncMock(return_value=True)) as hot,
    ):
        response = client.post("/api/v1/channels/manage/ghost/wechat-login")

    assert response.status_code == 404
    hot.assert_not_awaited()


def test_whatsapp_status_keeps_404_when_not_registered(client: TestClient) -> None:
    gateway = MagicMock()
    gateway.bus.get_channel.return_value = None
    with patch("app.core.channel_bridge.channel_gateway", gateway):
        response = client.get("/api/v1/channels/manage/whatsapp/status")

    assert response.status_code == 404
    assert response.json()["success"] is False
