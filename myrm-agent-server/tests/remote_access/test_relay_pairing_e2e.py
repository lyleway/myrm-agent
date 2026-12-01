"""A phone behind a real relay goes from the hub to a takeover link, and a leaked token gets no further.

Everything between the phone and the pairing endpoints is real: the relay application, this desktop's connector and its
policy, the E2EE handshake pinned to the key in the link, loopback sockets, the middleware chain the server runs (its
admission layer reads the connector's marker to class the relayed requests) and the production pairing routes. Two parts
stand in: the web app's pages (the web app serves them, not this server) and the chat lookup (it needs a database). A tap
in front of the relay records every byte it carries, so "no token crosses the relay in the clear" is checked against bytes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from starlette.responses import HTMLResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.remote_access.router import router as remote_access_router
from app.config.settings import settings
from app.remote_access.e2ee import E2EE_PAIR_CIPHERTEXT_HEADER, b64url_decode, b64url_encode
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    parse_pairing_token,
)
from app.remote_access.relay import LinkState, RelayManager
from app.server.middlewares import register_middlewares
from app.services.chat.chat_service import ChatService
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.relay_rig import FAST_BACKOFF, STEP_SECONDS, RecordingTap, real_relay, serve_asgi

pytestmark = pytest.mark.usefixtures("remote_webui")

_ISSUE = "/api/v1/remote-access/pairing-token"
_REFRESH = f"{_ISSUE}/refresh"
_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"
_EXISTING = "chat-existing"
_OTHER = "chat-other"

# The purpose and the chat a token is for.
Reach = tuple[str, str | None]


@pytest.fixture(autouse=True)
def _chats(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ChatService, "get_chat_metadata", AsyncMock(side_effect=lambda chat_id: object() if chat_id == _EXISTING else None)
    )


def _local_webui() -> ASGIApp:
    """The page of the web app in front of the server, the way the web app fronts it, and the server as it runs."""
    server = FastAPI()
    server.include_router(remote_access_router, prefix="/api/v1/remote-access")
    register_middlewares(server)

    async def webui(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == "/mobile":
            await HTMLResponse("<html><body>mobile page</body></html>")(scope, receive, send)
        else:
            await server(scope, receive, send)

    return webui


@dataclass(slots=True)
class Rig:
    phone: httpx.AsyncClient
    tap: RecordingTap
    device_id: str
    webui_port: int


@pytest.fixture
async def rig(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Rig]:
    async with serve_asgi(_local_webui()) as webui_port, real_relay() as relay_port, RecordingTap(relay_port) as tap:
        monkeypatch.setattr(settings.webui, "port", webui_port)
        manager = RelayManager(backoff=FAST_BACKOFF)
        await manager.configure(base_url=f"http://127.0.0.1:{tap.port}", token="t" * 32)
        try:
            async with asyncio.timeout(STEP_SECONDS):
                while manager.status().state is not LinkState.CONNECTED:
                    await asyncio.sleep(0.01)
            monkeypatch.setattr("app.remote_access.relay.manager._manager", manager)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{tap.port}", follow_redirects=True) as phone:
                yield Rig(phone, tap, manager.status().device_id, webui_port)
        finally:
            await manager.shutdown()


async def _open_hub(rig: Rig) -> tuple[E2EEBrowser, str]:
    """The desktop issues the hub link and the phone follows it: a session pinned to the desktop's key, and the hub token."""
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{rig.webui_port}") as desktop:
        issued = await desktop.post(_ISSUE, json={"purpose": MOBILE_HUB_LIST_PURPOSE})
    assert issued.status_code == 200
    secrets = parse_qs(urlsplit(issued.json()["data"]["mobileUrl"]).fragment)

    landing = await rig.phone.get(issued.json()["data"]["mobileUrl"])
    assert landing.status_code == 200
    handshake, hello = E2EEBrowser.begin(b64url_decode(secrets["e2ee"][0]))
    ready = await rig.phone.post(_HANDSHAKE, json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)})
    assert ready.status_code == 200
    return E2EEBrowser.finish(handshake, b64url_decode(ready.json()["data"]["msg"])), secrets["pair"][0]


async def _post(
    rig: Rig, browser: E2EEBrowser, path: str, token: str | None, payload: dict[str, str] | None
) -> tuple[int, object]:
    """One sealed POST with the token sealed beside it, the only form a relayed request can carry a token in."""
    headers = dict(browser.headers())
    if token is not None:
        headers[E2EE_PAIR_CIPHERTEXT_HEADER] = browser.pair_header("POST", path, token)
    content = browser.body("POST", path, payload) if payload is not None else None
    response = await rig.phone.post(path, headers=headers, content=content)
    return response.status_code, browser.open_json("POST", path, response.content)


def _issued(body: object) -> tuple[str, Reach]:
    """The token an answer carries and what it is for."""
    assert isinstance(body, dict) and isinstance(body["data"], dict), body
    token = body["data"]["token"]
    assert isinstance(token, str)
    parsed = parse_pairing_token(token)
    assert parsed is not None
    return token, (parsed["purpose"], parsed["chat_id"])


async def test_the_phone_goes_from_the_hub_to_a_takeover_link_and_no_token_crosses_the_relay_in_the_clear(rig: Rig) -> None:
    browser, hub = await _open_hub(rig)

    answered, body = await _post(rig, browser, _ISSUE, hub, {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _EXISTING})
    assert answered == 200
    control, reach = _issued(body)
    assert reach == (MOBILE_HUB_CONTROL_PURPOSE, _EXISTING)

    answered, body = await _post(rig, browser, _ISSUE, control, {"purpose": BROWSER_TAKEOVER_PURPOSE, "chat_id": _EXISTING})
    assert answered == 200
    takeover, reach = _issued(body)
    assert reach == (BROWSER_TAKEOVER_PURPOSE, _EXISTING)

    renewed: list[str] = []
    for held, expected in (
        (hub, (MOBILE_HUB_LIST_PURPOSE, None)),
        (control, (MOBILE_HUB_CONTROL_PURPOSE, _EXISTING)),
        (takeover, (BROWSER_TAKEOVER_PURPOSE, _EXISTING)),
    ):
        answered, body = await _post(rig, browser, _REFRESH, held, None)
        assert answered == 200
        token, reach = _issued(body)
        assert reach == expected
        renewed.append(token)

    seen = bytes(rig.tap.captured)
    assert _ISSUE.encode() in seen, "the tap saw nothing of the exchange"
    for token in (hub, control, takeover, *renewed):
        assert token.encode() not in seen


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"purpose": MOBILE_HUB_LIST_PURPOSE}, id="the-hub-list"),
        pytest.param({"purpose": BROWSER_TAKEOVER_PURPOSE, "chat_id": _OTHER}, id="the-takeover-of-another-chat"),
        pytest.param({"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _EXISTING}, id="a-second-control-token"),
    ],
)
async def test_a_control_token_that_leaks_gets_no_further_than_its_own_chat_through_the_relay(
    rig: Rig, payload: dict[str, str]
) -> None:
    browser, hub = await _open_hub(rig)
    _, body = await _post(rig, browser, _ISSUE, hub, {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _EXISTING})
    control, _ = _issued(body)

    answered, _ = await _post(rig, browser, _ISSUE, control, payload)

    assert answered == 403


async def test_a_phone_without_a_token_gets_nothing_through_the_relay(rig: Rig) -> None:
    """The admission layer takes the relayed request for what it is: without a token the server refuses it."""
    browser, _ = await _open_hub(rig)

    answered, _ = await _post(rig, browser, _ISSUE, None, {"purpose": MOBILE_HUB_LIST_PURPOSE})

    assert answered == 401
