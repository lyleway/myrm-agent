"""Revoking pairing credentials cascades through native push device registrations of the revoked classes."""

from __future__ import annotations

import importlib
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy import delete
from starlette.requests import Request

from app.core.security.auth.connection_registry import CredentialClass
from app.core.web_push.native_push import (
    MobilePushDeviceService,
    current_host_id,
    get_mobile_push_device_service,
)
from app.database.connection import get_session
from app.database.models import MobilePushDevice
from app.services.webui.auth_service import WebuiAuthService
from app.services.webui.temp_token import TempTokenService

auth_module = importlib.import_module("app.services.webui.auth_service")

pytestmark = pytest.mark.usefixtures("tokens")

_OTHER_HOST = "c" * 32


def _request() -> Request:
    return cast(Request, SimpleNamespace(client=SimpleNamespace(host="10.0.0.1")))


@pytest.fixture
async def clean_devices(tokens: TempTokenService) -> AsyncIterator[None]:
    hosts = (current_host_id(), _OTHER_HOST)

    async def clear() -> None:
        async with get_session() as session:
            await session.execute(delete(MobilePushDevice).where(MobilePushDevice.host_id.in_(hosts)))
            await session.commit()

    await clear()
    yield
    await clear()


async def _seed() -> None:
    service = MobilePushDeviceService()
    host = current_host_id()
    for host_id, device_id, credential_class in (
        (host, "pair-device", CredentialClass.PAIR),
        (host, "browser-device", CredentialClass.BROWSER),
        (host, "open-device", CredentialClass.OPEN_NETWORK),
        (_OTHER_HOST, "other-host-pair", CredentialClass.PAIR),
    ):
        await service.register_device(
            host_id=host_id,
            device_id=device_id,
            transport="apns",
            token=f"token-{device_id}",
            credential_class=credential_class,
        )


@pytest.mark.asyncio
async def test_revoking_the_pair_class_removes_this_hosts_pair_registrations_only(
    clean_devices: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed()
    monkeypatch.setattr(auth_module, "rotate_pairing_key", lambda: None)
    monkeypatch.setattr(auth_module, "report_revocation", lambda *args, **kwargs: None)

    await WebuiAuthService()._revoke_credentials(  # noqa: SLF001
        _request(), frozenset({CredentialClass.PAIR}), "change_password"
    )

    host = current_host_id()
    remaining = await get_mobile_push_device_service().list_devices(host_id=host)
    assert [row.device_id for row in remaining] == ["browser-device", "open-device"]
    other = await get_mobile_push_device_service().list_devices(host_id=_OTHER_HOST)
    assert [row.device_id for row in other] == ["other-host-pair"]


@pytest.mark.asyncio
async def test_turning_protection_on_clears_every_revocable_registration(
    clean_devices: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed()
    monkeypatch.setattr(auth_module, "rotate_session_signing_key", lambda: None)
    monkeypatch.setattr(auth_module, "rotate_pairing_key", lambda: None)
    monkeypatch.setattr(auth_module, "report_revocation", lambda *args, **kwargs: None)

    await WebuiAuthService().update_protection_enabled(_request(), enabled=True)

    assert await get_mobile_push_device_service().list_devices(host_id=current_host_id()) == []
    other = await get_mobile_push_device_service().list_devices(host_id=_OTHER_HOST)
    assert [row.device_id for row in other] == ["other-host-pair"]
