"""Native push device registry: host/device isolation, upsert, unregister and credential-class cleanup."""

from __future__ import annotations

import stat
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import delete

from app.config.settings import settings
from app.core.security.auth.connection_registry import CredentialClass
from app.core.web_push.native_push import (
    MobilePushDeviceService,
    MobilePushTransport,
    current_host_id,
    get_mobile_push_device_service,
)
from app.database.connection import get_session
from app.database.models import MobilePushDevice

_HOST_A = "a" * 32
_HOST_B = "b" * 32


@pytest.fixture
async def clean_devices() -> AsyncIterator[None]:
    async with get_session() as session:
        await session.execute(delete(MobilePushDevice).where(MobilePushDevice.host_id.in_([_HOST_A, _HOST_B])))
        await session.commit()
    yield
    async with get_session() as session:
        await session.execute(delete(MobilePushDevice).where(MobilePushDevice.host_id.in_([_HOST_A, _HOST_B])))
        await session.commit()


@pytest.mark.asyncio
async def test_register_upserts_one_row_per_host_device_transport(clean_devices: None) -> None:
    service = MobilePushDeviceService()
    await service.register_device(
        host_id=_HOST_A,
        device_id="device-1",
        transport=MobilePushTransport.APNS,
        token="apns-token-1",
        credential_class=CredentialClass.PAIR,
    )
    await service.register_device(
        host_id=_HOST_A,
        device_id="device-1",
        transport="apns",
        token="apns-token-2",
        credential_class=CredentialClass.BROWSER,
    )

    rows = await service.list_devices(host_id=_HOST_A)

    assert [(row.device_id, row.transport, row.token, row.credential_class) for row in rows] == [
        ("device-1", MobilePushTransport.APNS, "apns-token-2", "browser")
    ]

    await service.register_device(
        host_id=_HOST_A,
        device_id="device-1",
        transport="fcm",
        token="fcm-token-1",
        credential_class=CredentialClass.PAIR,
    )
    assert [row.transport for row in await service.list_devices(host_id=_HOST_A)] == [
        MobilePushTransport.APNS,
        MobilePushTransport.FCM,
    ]


@pytest.mark.asyncio
async def test_same_device_id_on_another_host_is_isolated(clean_devices: None) -> None:
    service = MobilePushDeviceService()
    await service.register_device(
        host_id=_HOST_A, device_id="device-1", transport="apns", token="host-a-token", credential_class=CredentialClass.PAIR
    )
    await service.register_device(
        host_id=_HOST_B, device_id="device-1", transport="apns", token="host-b-token", credential_class=CredentialClass.PAIR
    )

    assert [row.token for row in await service.list_devices(host_id=_HOST_A)] == ["host-a-token"]
    assert [row.token for row in await service.list_devices(host_id=_HOST_B)] == ["host-b-token"]

    assert await service.unregister_device(host_id=_HOST_A, device_id="device-1") == 1
    assert await service.list_devices(host_id=_HOST_A) == []
    assert [row.token for row in await service.list_devices(host_id=_HOST_B)] == ["host-b-token"]


@pytest.mark.asyncio
async def test_unregister_is_scoped_by_device_and_optional_transport(clean_devices: None) -> None:
    service = MobilePushDeviceService()
    for device_id, transport, token in (
        ("device-1", "apns", "a-1"),
        ("device-1", "fcm", "f-1"),
        ("device-2", "apns", "a-2"),
    ):
        await service.register_device(
            host_id=_HOST_A,
            device_id=device_id,
            transport=transport,
            token=token,
            credential_class=CredentialClass.PAIR,
        )

    assert await service.unregister_device(host_id=_HOST_A, device_id="device-1", transport="apns") == 1
    assert [row.token for row in await service.list_devices(host_id=_HOST_A)] == ["f-1", "a-2"]

    assert await service.unregister_device(host_id=_HOST_A, device_id="missing") == 0
    assert await service.unregister_device(host_id=_HOST_A, device_id="device-1") == 1
    assert [row.device_id for row in await service.list_devices(host_id=_HOST_A)] == ["device-2"]


@pytest.mark.asyncio
async def test_revocation_cleanup_removes_only_revoked_classes_on_that_host(clean_devices: None) -> None:
    service = MobilePushDeviceService()
    cases = (
        (_HOST_A, "pair-device", CredentialClass.PAIR),
        (_HOST_A, "browser-device", CredentialClass.BROWSER),
        (_HOST_A, "open-device", CredentialClass.OPEN_NETWORK),
        (_HOST_A, "sandbox-device", None),
        (_HOST_B, "other-host-pair", CredentialClass.PAIR),
    )
    for index, (host_id, device_id, credential_class) in enumerate(cases):
        await service.register_device(
            host_id=host_id,
            device_id=device_id,
            transport="fcm",
            token=f"token-{index}",
            credential_class=credential_class,
        )

    removed = await service.remove_by_credential_class({CredentialClass.PAIR}, host_id=_HOST_A)

    assert removed == 1
    assert [row.device_id for row in await service.list_devices(host_id=_HOST_A)] == [
        "browser-device",
        "open-device",
        "sandbox-device",
    ]
    assert [row.device_id for row in await service.list_devices(host_id=_HOST_B)] == ["other-host-pair"]
    assert await service.remove_by_credential_class({}, host_id=_HOST_A) == 0


@pytest.mark.asyncio
async def test_delivery_payloads_share_the_plaintext_free_outer_contract(clean_devices: None) -> None:
    service = MobilePushDeviceService()
    await service.register_device(
        host_id=_HOST_A,
        device_id="device-1",
        transport="apns",
        token="secret-device-token",
        credential_class=CredentialClass.PAIR,
    )
    await service.register_device(
        host_id=_HOST_A, device_id="device-2", transport="fcm", token="another-token", credential_class=CredentialClass.PAIR
    )

    deliveries = await service.delivery_payloads(
        host_id=_HOST_A,
        push_type="approval_request",
        chat_id="chat-1",
        envelope="c2VhbGVkLWVudmVsb3Bl",
    )

    assert [delivery.device_id for delivery in deliveries] == ["device-1", "device-2"]
    for delivery in deliveries:
        assert delivery.payload == {
            "type": "approval_request",
            "chatId": "chat-1",
            "envelope": "c2VhbGVkLWVudmVsb3Bl",
        }
        assert delivery.token not in str(delivery.payload)
    assert deliveries[0].payload is not deliveries[1].payload


@pytest.mark.asyncio
async def test_invalid_registration_fields_are_refused(clean_devices: None) -> None:
    service = MobilePushDeviceService()
    with pytest.raises(ValueError, match="host_id"):
        await service.register_device(
            host_id="not-a-host", device_id="device-1", transport="apns", token="t", credential_class=None
        )
    with pytest.raises(ValueError, match="device_id"):
        await service.register_device(host_id=_HOST_A, device_id="bad device", transport="apns", token="t", credential_class=None)
    with pytest.raises(ValueError, match="token"):
        await service.register_device(
            host_id=_HOST_A, device_id="device-1", transport="apns", token="bad token", credential_class=None
        )
    with pytest.raises(ValueError, match="token"):
        await service.register_device(
            host_id=_HOST_A, device_id="device-1", transport="apns", token="bad\x7ftoken", credential_class=None
        )
    with pytest.raises(ValueError, match="transport"):
        await service.register_device(
            host_id=_HOST_A, device_id="device-1", transport="web_push", token="token-1", credential_class=None
        )


def test_host_id_is_stable_and_isolated_per_state_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host_a = tmp_path / "host-a"
    host_b = tmp_path / "host-b"
    monkeypatch.setattr(settings.database, "state_dir", str(host_a))
    first = current_host_id()
    assert first == current_host_id()
    assert len(first) == 32 and int(first, 16) >= 0
    host_id_file = host_a / "mobile_push" / "host_id"
    assert stat.S_IMODE(host_id_file.stat().st_mode) == 0o600

    monkeypatch.setattr(settings.database, "state_dir", str(host_b))
    second = current_host_id()
    assert second != first
    assert second == current_host_id()


def test_service_accessor_returns_one_singleton() -> None:
    assert get_mobile_push_device_service() is get_mobile_push_device_service()
