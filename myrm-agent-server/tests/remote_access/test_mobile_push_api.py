"""Native APNs/FCM device token registration over the sealed mobile channel."""

from __future__ import annotations

import json

from starlette.testclient import TestClient

from app.core.web_push.native_push import current_host_id
from app.remote_access.pairing import MOBILE_HUB_CONTROL_PURPOSE, MOBILE_HUB_LIST_PURPOSE, create_pairing_token
from tests.support.sealed_phone import SealedPhone

_REGISTER = "/api/v1/remote-access/mobile/push/register"
_UNREGISTER = "/api/v1/remote-access/mobile/push/unregister"
_APNS_TOKEN = "a1b2c3d4" * 8
_FCM_TOKEN = "fcm-token:APA91b-abcdef_123456"


def _hub_token() -> str:
    return create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)


def _data(body: object) -> dict[str, object]:
    assert isinstance(body, dict)
    data = body["data"]
    assert isinstance(data, dict)
    return data


def test_hub_list_token_registers_apns_and_fcm_without_echoing_or_logging_the_token(server_client: TestClient, caplog) -> None:
    phone = SealedPhone(server_client)

    status, body = phone.call(
        "POST",
        _REGISTER,
        _hub_token(),
        {"deviceId": "device-a", "transport": "apns", "token": _APNS_TOKEN},
    )

    assert status == 200
    assert _data(body) == {
        "hostId": current_host_id(),
        "deviceId": "device-a",
        "transport": "apns",
        "registered": True,
    }
    assert _APNS_TOKEN not in json.dumps(body)
    assert _APNS_TOKEN not in caplog.text


def test_registration_is_filed_under_the_pair_credential_class(server_client: TestClient) -> None:
    import asyncio

    from app.core.web_push.native_push import get_mobile_push_device_service

    phone = SealedPhone(server_client)
    status, _ = phone.call(
        "POST",
        _REGISTER,
        _hub_token(),
        {"deviceId": "device-class", "transport": "fcm", "token": _FCM_TOKEN},
    )

    assert status == 200
    rows = asyncio.run(get_mobile_push_device_service().list_devices(host_id=current_host_id(), device_id="device-class"))
    assert [(row.token, row.credential_class) for row in rows] == [(_FCM_TOKEN, "pair")]


def test_registration_rejects_a_host_id_that_is_not_this_host(server_client: TestClient) -> None:
    phone = SealedPhone(server_client)

    status, _ = phone.call(
        "POST",
        _REGISTER,
        _hub_token(),
        {
            "deviceId": "device-other-host",
            "transport": "fcm",
            "token": _FCM_TOKEN,
            "hostId": "0123456789abcdef0123456789abcdef",
        },
    )

    assert status == 409


def test_unregister_removes_only_that_device_and_transport(server_client: TestClient) -> None:
    phone = SealedPhone(server_client)
    hub = _hub_token()
    for device_id, transport, token in (
        ("device-1", "apns", _APNS_TOKEN),
        ("device-1", "fcm", _FCM_TOKEN),
        ("device-2", "apns", "b2c3d4e5" * 8),
    ):
        status, _ = phone.call(
            "POST",
            _REGISTER,
            hub,
            {"deviceId": device_id, "transport": transport, "token": token},
        )
        assert status == 200

    status, body = phone.call("POST", _UNREGISTER, hub, {"deviceId": "device-1", "transport": "apns"})
    assert (status, _data(body)) == (
        200,
        {"hostId": current_host_id(), "deviceId": "device-1", "transport": "apns", "removed": True},
    )

    status, body = phone.call("POST", _UNREGISTER, hub, {"deviceId": "device-1"})
    assert (status, _data(body)["removed"]) == (200, True)

    status, body = phone.call("POST", _UNREGISTER, hub, {"deviceId": "device-2"})
    assert (status, _data(body)["removed"]) == (200, True)

    status, body = phone.call("POST", _UNREGISTER, hub, {"deviceId": "device-2"})
    assert (status, _data(body)["removed"]) == (200, False)


def test_push_registration_requires_a_hub_list_token_and_the_post_method(server_client: TestClient) -> None:
    phone = SealedPhone(server_client)
    control = create_pairing_token(chat_id="chat-1", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    payload = {"deviceId": "device-denied", "transport": "apns", "token": _APNS_TOKEN}

    assert phone.call("POST", _REGISTER, None, payload)[0] == 401
    assert phone.call("POST", _REGISTER, control, payload)[0] == 401
    assert phone.call("GET", _REGISTER, _hub_token())[0] == 401
    assert phone.call("POST", _UNREGISTER, control, {"deviceId": "device-denied"})[0] == 401


def test_a_push_registration_through_the_relay_is_admitted_sealed_only() -> None:
    from app.remote_access.relay.policy import admit
    from app.remote_access.relay.protocol import OpenRequest

    sealed = [("X-E2EE-Session", "session-1")]
    request = OpenRequest("POST", _REGISTER, sealed, "203.0.113.9")

    assert admit(request) is None
    assert admit(OpenRequest("POST", _REGISTER, [], "203.0.113.9")) == (
        "API calls through the relay must be end-to-end encrypted"
    )
