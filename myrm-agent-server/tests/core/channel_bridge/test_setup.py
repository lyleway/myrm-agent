from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest

from app.core.channel_bridge import channel_factory as factory_module
from app.core.channel_bridge import credential_spec as credential_spec_module
from app.core.channel_bridge.setup import instances as instances_module
from app.core.channel_bridge.skill_command_handler import ChannelSkillCommandHandler
from app.services.event.app_event_bus import AppEvent


class _FakeEventBus:
    def subscribe(self) -> asyncio.Queue[AppEvent]:
        return asyncio.Queue()

    def unsubscribe(self, queue: asyncio.Queue[AppEvent]) -> None:
        pass


class _FakeChannel:
    def __init__(self, name: str) -> None:
        self.name = name
        self.display_name = ""


class _FakeBus:
    def __init__(self) -> None:
        self.channels: dict[str, _FakeChannel] = {}

    def get_channel(self, name: str) -> _FakeChannel | None:
        return self.channels.get(name)


class _FakeGateway:
    def __init__(self) -> None:
        self.enable_kwargs: dict[str, object] | None = None
        self.started = False
        self.registered: list[object] = []
        self.bus = _FakeBus()
        self.added: list[_FakeChannel] = []

    def register(self, channel: object) -> None:
        self.registered.append(channel)

    async def add_channel(self, channel: _FakeChannel) -> None:
        self.added.append(channel)

    def enable_bidirectional(self, **kwargs: object) -> None:
        self.enable_kwargs = kwargs

    def set_status_change_callback(self, callback: object) -> None:
        self.status_callback = callback

    def set_groups_change_callback(self, callback: object) -> None:
        self.groups_callback = callback

    def set_connection_change_callback(self, callback: object) -> None:
        self.connection_callback = callback

    async def start(self) -> None:
        self.started = True


class _FakeNotificationDispatcher:
    def __init__(self, event_bus: object) -> None:
        self.event_bus = event_bus
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.started = False


async def _empty_channels() -> AsyncIterator[object]:
    if False:
        yield None


@pytest.mark.asyncio
async def test_start_channel_gateway_enables_core_router_in_cp_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.channel_bridge import setup as setup_module
    from app.core.channel_bridge.setup import gateway as gateway_module
    from app.core.channel_bridge.setup import state as state_module
    from app.services.event import app_event_bus as event_bus_module

    fake_gateway = _FakeGateway()

    monkeypatch.setattr(gateway_module, "channel_gateway", fake_gateway)
    monkeypatch.setattr(instances_module, "channel_gateway", fake_gateway)
    monkeypatch.setattr(gateway_module, "create_all_channels", _empty_channels)
    monkeypatch.setattr(gateway_module, "is_local_mode", lambda: False)
    monkeypatch.setattr(gateway_module, "_restore_channel_instances", AsyncMock())
    monkeypatch.setattr(gateway_module, "NotificationDispatcher", _FakeNotificationDispatcher)
    monkeypatch.setattr(event_bus_module, "get_event_bus", lambda: _FakeEventBus())

    await setup_module.start_channel_gateway()

    assert fake_gateway.started is True
    assert fake_gateway.enable_kwargs is not None
    assert fake_gateway.enable_kwargs["policy_provider"] is not None
    assert fake_gateway.enable_kwargs["topic_resolver"] is not None
    assert isinstance(fake_gateway.enable_kwargs["skill_command_handler"], ChannelSkillCommandHandler)
    assert state_module._notification_dispatcher is not None


class _FakeChannelFactory:
    """Stands in for ``create_channel_instance``; the instance IDs in ``failing`` raise instead of being created."""

    def __init__(self, failing: frozenset[str]) -> None:
        self.calls: list[tuple[str, str, dict[str, str] | None]] = []
        self._failing = failing

    async def create_channel_instance(
        self, channel_type: str, instance_id: str, credentials: dict[str, str] | None = None
    ) -> _FakeChannel:
        self.calls.append((channel_type, instance_id, credentials))
        if instance_id in self._failing:
            raise RuntimeError(f"cannot create {instance_id}")
        return _FakeChannel(f"{channel_type}_{instance_id}")


def _wire_restore(
    monkeypatch: pytest.MonkeyPatch,
    persisted: list[dict[str, str]],
    failing: frozenset[str] = frozenset(),
) -> tuple[_FakeGateway, _FakeChannelFactory]:
    """Point ``_restore_channel_instances`` at the persisted list, a fake factory and a fake gateway."""
    gateway = _FakeGateway()
    factory = _FakeChannelFactory(failing)
    monkeypatch.setattr(instances_module, "channel_gateway", gateway)
    monkeypatch.setattr(factory_module, "load_persisted_instances", AsyncMock(return_value=persisted))
    monkeypatch.setattr(factory_module, "create_channel_instance", factory.create_channel_instance)
    monkeypatch.setattr(instances_module, "_load_instance_credentials", AsyncMock(side_effect=lambda name: {"loaded_for": name}))
    return gateway, factory


@pytest.mark.asyncio
async def test_restore_registers_every_persisted_instance_with_its_own_credentials_and_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway, factory = _wire_restore(
        monkeypatch,
        [
            {"channelType": "feishu", "instanceId": "a1", "displayName": "Ops bot", "label": "unused"},
            {"channelType": "telegram", "instanceId": "b2", "label": "Label only"},
            {"channelType": "wechat", "instanceId": "c3"},
            {"channelType": "slack", "instanceId": "d4", "channelName": "slack_d4", "displayName": "Both"},
        ],
    )

    await instances_module._restore_channel_instances()

    assert factory.calls == [
        ("feishu", "a1", {"loaded_for": "feishu_a1"}),
        ("telegram", "b2", {"loaded_for": "telegram_b2"}),
        ("wechat", "c3", {"loaded_for": "wechat_c3"}),
        ("slack", "d4", {"loaded_for": "slack_d4"}),
    ]
    assert [(channel.name, channel.display_name) for channel in gateway.added] == [
        ("feishu_a1", "Ops bot"),
        ("telegram_b2", "Label only"),
        ("wechat_c3", ""),
        ("slack_d4", "Both"),
    ]


@pytest.mark.asyncio
async def test_restore_renames_the_running_default_channel_and_creates_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway, factory = _wire_restore(
        monkeypatch,
        [
            {"channelType": "feishu", "channelName": "feishu", "displayName": "Renamed"},
            {"channelType": "telegram", "channelName": "telegram", "displayName": "Nobody home"},
        ],
    )
    default_channel = _FakeChannel("feishu")
    gateway.bus.channels["feishu"] = default_channel

    await instances_module._restore_channel_instances()

    assert default_channel.display_name == "Renamed"
    assert factory.calls == []
    assert gateway.added == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"instanceId": "a1"}, id="no-channel-type"),
        pytest.param({"channelType": "feishu"}, id="no-instance-id-and-nothing-to-rename"),
        pytest.param({"channelType": "feishu", "channelName": "feishu"}, id="channel-name-without-display-name"),
        pytest.param({}, id="empty"),
    ],
)
async def test_restore_skips_entries_it_cannot_identify(monkeypatch: pytest.MonkeyPatch, entry: dict[str, str]) -> None:
    gateway, factory = _wire_restore(monkeypatch, [entry])

    await instances_module._restore_channel_instances()

    assert factory.calls == []
    assert gateway.added == []


@pytest.mark.asyncio
async def test_restore_keeps_going_after_one_instance_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    gateway, _ = _wire_restore(
        monkeypatch,
        [
            {"channelType": "telegram", "instanceId": "first"},
            {"channelType": "feishu", "instanceId": "bad"},
            {"channelType": "wechat", "instanceId": "last"},
        ],
        failing=frozenset({"bad"}),
    )

    with caplog.at_level(logging.WARNING, logger=instances_module.logger.name):
        await instances_module._restore_channel_instances()

    assert [channel.name for channel in gateway.added] == ["telegram_first", "wechat_last"]
    assert "Failed to restore instance feishu_bad" in caplog.text


@pytest.mark.asyncio
async def test_restore_survives_an_unreadable_instance_store(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    gateway, factory = _wire_restore(monkeypatch, [])
    monkeypatch.setattr(factory_module, "load_persisted_instances", AsyncMock(side_effect=RuntimeError("store down")))

    with caplog.at_level(logging.WARNING, logger=instances_module.logger.name):
        await instances_module._restore_channel_instances()

    assert "Failed to load persisted channel instances" in caplog.text
    assert factory.calls == []
    assert gateway.added == []


@pytest.mark.asyncio
async def test_load_instance_credentials_reads_the_instance_key_and_flattens_values(monkeypatch: pytest.MonkeyPatch) -> None:
    load_from_db = AsyncMock(return_value={"appId": "cli_x", "useLark": False, "retries": 3})
    monkeypatch.setattr(credential_spec_module, "load_from_db", load_from_db)

    credentials = await instances_module._load_instance_credentials("feishu_a1b2c3")

    load_from_db.assert_awaited_once_with("feishu_a1b2c3Credentials")
    assert credentials == {"appId": "cli_x", "useLark": "false", "retries": "3"}


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, {}], ids=["nothing-stored", "empty-record"])
async def test_load_instance_credentials_is_none_when_the_instance_has_none(
    monkeypatch: pytest.MonkeyPatch, stored: dict[str, object] | None
) -> None:
    monkeypatch.setattr(credential_spec_module, "load_from_db", AsyncMock(return_value=stored))

    assert await instances_module._load_instance_credentials("feishu_a1b2c3") is None
