"""Dynamic channel route lifecycle: guard, swap, removal and gateway hooks."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.channels.core.base import BaseChannel
from app.channels.core.gateway import ChannelGateway
from app.channels.implementations.fastapi.registry import ChannelRouteRegistry
from app.channels.protocols.route_registrar import HttpMethod, RouteMetadata
from app.channels.types import ChannelStatus, OutboundMessage


class _Reply:
    status_code = 200
    headers: dict[str, str] = {}

    def __init__(self, body: bytes) -> None:
        self.body = body


class _StubChannel(BaseChannel):
    name = "hooky"

    def __init__(self, name: str, body: bytes) -> None:
        super().__init__()
        self.name = name
        self.channel_type = name
        self._body = body
        self._status = ChannelStatus.RUNNING

    async def send(self, msg: OutboundMessage) -> str | None:
        return None

    def register_routes(self, registrar: object) -> None:
        async def handler(_request: object) -> _Reply:
            return _Reply(self._body)

        registrar.add_route(  # type: ignore[attr-defined]
            HttpMethod.POST,
            "hook",
            handler,
            RouteMetadata(description="test hook"),
        )


class _FakeBus:
    def __init__(self) -> None:
        self.channels: dict[str, Any] = {}

    def get_channel(self, name: str) -> Any | None:
        return self.channels.get(name)


class _FakeGateway:
    def __init__(self) -> None:
        self.bus = _FakeBus()


def _route_count(app: FastAPI, path: str) -> int:
    return sum(1 for route in app.routes if getattr(route, "path", None) == path)


def test_route_guard_swap_removal_and_readd_reuse_one_fastapi_route() -> None:
    gateway = _FakeGateway()
    first = _StubChannel("hooky", b"v1")
    gateway.bus.channels["hooky"] = first
    app = FastAPI()
    registry = ChannelRouteRegistry(gateway)  # type: ignore[arg-type]
    registry.register_all(app)
    client = TestClient(app, raise_server_exceptions=False)
    path = "/api/channels/hooky/hook"

    assert client.post(path).content == b"v1"
    assert _route_count(app, path) == 1

    first._status = ChannelStatus.DISABLED
    response = client.post(path)
    assert response.status_code == 503
    assert response.json() == {"error": "Channel is not running"}

    first._status = ChannelStatus.RUNNING
    replacement = _StubChannel("hooky", b"v2")
    gateway.bus.channels["hooky"] = replacement
    registry.sync_channel("hooky", replacement)

    assert client.post(path).content == b"v2"
    assert _route_count(app, path) == 1
    assert registry.get_route_count("hooky") == 1

    del gateway.bus.channels["hooky"]
    registry.drop_channel("hooky")
    assert client.post(path).status_code == 404
    assert registry.get_route_count("hooky") is None

    gateway.bus.channels["hooky"] = replacement
    registry.sync_channel("hooky", replacement)
    assert client.post(path).content == b"v2"
    assert _route_count(app, path) == 1


def test_multi_instance_routes_use_the_instance_channel_name() -> None:
    gateway = _FakeGateway()
    instance = _StubChannel("hooky_ab12", b"instance")
    gateway.bus.channels["hooky_ab12"] = instance
    app = FastAPI()
    registry = ChannelRouteRegistry(gateway)  # type: ignore[arg-type]
    registry.register_all(app)
    client = TestClient(app, raise_server_exceptions=False)

    assert client.post("/api/channels/hooky_ab12/hook").content == b"instance"
    assert registry.get_route_count("hooky_ab12") == 1


@pytest.mark.asyncio
async def test_gateway_lifecycle_hooks_notify_route_sync() -> None:
    gateway = ChannelGateway()
    events: list[tuple[str, object | None]] = []
    gateway.set_route_sync_callback(lambda name, channel: events.append((name, channel)))
    default = _StubChannel("hooky", b"default")
    gateway.register(default)
    await gateway.start()
    try:
        assert events[-1] == ("hooky", default)

        instance = _StubChannel("hooky_i1", b"i1")
        await gateway.add_channel(instance)
        assert events[-1] == ("hooky_i1", instance)

        replacement = _StubChannel("hooky_i1", b"i2")
        await gateway.swap_channel(replacement, instance)
        assert ("hooky_i1", None) in events
        assert events[-1] == ("hooky_i1", replacement)

        await gateway.remove_channel("hooky_i1")
        assert events[-1] == ("hooky_i1", None)
    finally:
        await gateway.stop()


def test_failed_swap_unbinds_the_old_handler_instead_of_serving_it() -> None:
    class _BrokenChannel(_StubChannel):
        def register_routes(self, registrar: object) -> None:
            raise RuntimeError("bad route definition")

    gateway = _FakeGateway()
    previous = _StubChannel("hooky", b"v1")
    gateway.bus.channels["hooky"] = previous
    app = FastAPI()
    registry = ChannelRouteRegistry(gateway)  # type: ignore[arg-type]
    registry.register_all(app)
    client = TestClient(app, raise_server_exceptions=False)
    path = "/api/channels/hooky/hook"
    assert client.post(path).content == b"v1"

    broken = _BrokenChannel("hooky", b"never")
    gateway.bus.channels["hooky"] = broken
    registry.sync_channel("hooky", broken)

    assert client.post(path).status_code == 503
    assert registry.get_route_count("hooky") is None


def test_removed_route_in_swapped_instance_is_unbound_without_removing_fastapi_route() -> None:
    class _NoRouteChannel(_StubChannel):
        def register_routes(self, registrar: object) -> None:
            return None

    gateway = _FakeGateway()
    first = _StubChannel("hooky", b"v1")
    gateway.bus.channels["hooky"] = first
    app = FastAPI()
    registry = ChannelRouteRegistry(gateway)  # type: ignore[arg-type]
    registry.register_all(app)
    client = TestClient(app, raise_server_exceptions=False)
    path = "/api/channels/hooky/hook"
    assert client.post(path).content == b"v1"

    replacement = _NoRouteChannel("hooky", b"v2")
    gateway.bus.channels["hooky"] = replacement
    registry.sync_channel("hooky", replacement)

    assert registry.get_route_count("hooky") == 0
    assert client.post(path).status_code == 503
    assert _route_count(app, path) == 1


def test_four_webhook_providers_register_their_routes_and_respect_the_guard() -> None:
    from app.channels.providers.feishu.channel import FeishuChannel
    from app.channels.providers.msteams.channel import MSTeamsChannel
    from app.channels.providers.sms import SMSChannel
    from app.channels.providers.telegram.channel import TelegramChannel

    channels: dict[str, BaseChannel] = {
        "feishu": FeishuChannel(app_id="", app_secret=""),
        "sms": SMSChannel(account_sid="", auth_token="", phone_number=""),
        "teams": MSTeamsChannel(app_id="", app_password=""),
        "telegram": TelegramChannel(bot_token="123:fake"),
    }
    for channel in channels.values():
        channel._status = ChannelStatus.DISABLED
    gateway = _FakeGateway()
    gateway.bus.channels.update(channels)
    app = FastAPI()
    registry = ChannelRouteRegistry(gateway)  # type: ignore[arg-type]
    registry.register_all(app)

    client = TestClient(app, raise_server_exceptions=False)
    for name in channels:
        path = f"/api/channels/{name}/webhook"
        assert _route_count(app, path) == 1
        assert registry.get_route_count(name) == 1
        response = client.post(path, json={})
        assert response.status_code == 503
        assert response.json() == {"error": "Channel is not running"}


def test_init_channel_routes_installs_the_gateway_sync_hook_and_swaps_handlers() -> None:
    from app.core import channel_bridge

    class _Gateway:
        def __init__(self) -> None:
            self.bus = _FakeBus()
            self.callback: Any = None

        def set_route_sync_callback(self, callback: Any) -> None:
            self.callback = callback

    first = _StubChannel("hooky", b"v1")
    gateway = _Gateway()
    gateway.bus.channels["hooky"] = first
    app = FastAPI()
    original = channel_bridge.channel_gateway
    channel_bridge.channel_gateway = gateway  # type: ignore[assignment]
    try:
        channel_bridge.init_channel_routes(app)
        client = TestClient(app, raise_server_exceptions=False)
        path = "/api/channels/hooky/hook"
        assert client.post(path).content == b"v1"
        assert gateway.callback is not None

        replacement = _StubChannel("hooky", b"v2")
        gateway.bus.channels["hooky"] = replacement
        gateway.callback("hooky", replacement)
        assert client.post(path).content == b"v2"
        assert _route_count(app, path) == 1
    finally:
        channel_bridge.channel_gateway = original


@pytest.mark.parametrize(
    "status",
    [
        ChannelStatus.IDLE,
        ChannelStatus.DEGRADED,
        ChannelStatus.ERROR,
        ChannelStatus.STOPPED,
        ChannelStatus.DISABLED,
    ],
)
def test_non_running_channels_are_rejected_with_503(status: ChannelStatus) -> None:
    gateway = _FakeGateway()
    channel = _StubChannel("hooky", b"v1")
    channel._status = status
    gateway.bus.channels["hooky"] = channel
    app = FastAPI()
    registry = ChannelRouteRegistry(gateway)  # type: ignore[arg-type]
    registry.register_all(app)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post("/api/channels/hooky/hook")

    assert response.status_code == 503
    assert response.json() == {"error": "Channel is not running"}
