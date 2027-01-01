"""A phone behind a real relay goes from the hub to a takeover link, and a leaked token gets no further.

Everything between the phone and the pairing endpoints is real: the relay application, this desktop's connector and its
policy, the E2EE handshake pinned to the key in the link, loopback sockets, the middleware chain the server runs (its
admission layer reads the connector's marker to class the relayed requests) and the production pairing routes. Two parts
stand in: the web app's pages (the web app serves them, not this server) and the chat lookup (it needs a database). A tap
in front of the relay records every byte it carries, so "no token crosses the relay in the clear" is checked against bytes.

The phone is played twice: by a Python client that speaks the wire protocol, and (``-m e2e``) by the web app's own
phone-side code in a real Chromium, so the client that ships is the one that meets the server's rules.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from patchright.async_api import Browser, async_playwright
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
from tests.support.phone_client import phone_page
from tests.support.relay_rig import FAST_BACKOFF, STEP_SECONDS, RecordingTap, real_relay, serve_asgi

pytestmark = pytest.mark.usefixtures("remote_webui")

_ISSUE = "/api/v1/remote-access/pairing-token"
_REFRESH = f"{_ISSUE}/refresh"
_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"
_EXISTING = "chat-existing"
_OTHER = "chat-other"
_STUB_PAGE = "<html><body>mobile page</body></html>"

# The purpose and the chat a token is for.
Reach = tuple[str, str | None]


@pytest.fixture(autouse=True)
def _chats(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ChatService,
        "get_chat_metadata",
        AsyncMock(side_effect=lambda chat_id, **_kwargs: object() if chat_id == _EXISTING else None),
    )


def _local_webui(page: str) -> ASGIApp:
    """The page of the web app in front of the server, the way the web app fronts it, and the server as it runs."""
    server = FastAPI()
    server.include_router(remote_access_router, prefix="/api/v1/remote-access")
    register_middlewares(server)

    async def webui(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == "/mobile":
            await HTMLResponse(page)(scope, receive, send)
        else:
            await server(scope, receive, send)

    return webui


@dataclass(slots=True)
class Rig:
    phone: httpx.AsyncClient
    tap: RecordingTap
    device_id: str
    webui_port: int


@contextlib.asynccontextmanager
async def _behind_relay(monkeypatch: pytest.MonkeyPatch, page: str) -> AsyncIterator[Rig]:
    async with serve_asgi(_local_webui(page)) as webui_port, real_relay() as relay_port, RecordingTap(relay_port) as tap:
        monkeypatch.setattr(settings.webui, "port", webui_port)
        from app.remote_access.relay import manager as manager_module
        from app.server.runtime_dev_info import get_runtime_dev_info

        monkeypatch.setattr(
            manager_module,
            "get_runtime_dev_info",
            lambda: {**get_runtime_dev_info(), "backend_port": webui_port},
        )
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


@pytest.fixture
async def rig(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Rig]:
    async with _behind_relay(monkeypatch, _STUB_PAGE) as behind:
        yield behind


@pytest.fixture(scope="session")
def _phone_page(tmp_path_factory: pytest.TempPathFactory) -> str:
    return phone_page(tmp_path_factory.mktemp("phone"))


@pytest.fixture
async def phone_rig(monkeypatch: pytest.MonkeyPatch, _phone_page: str) -> AsyncIterator[Rig]:
    """The same rig whose ``/mobile`` page is the web app's own phone-side code."""
    async with _behind_relay(monkeypatch, _phone_page) as behind:
        yield behind


@pytest.fixture
async def chromium() -> AsyncIterator[Browser]:
    async with async_playwright() as playwright:
        if not Path(playwright.chromium.executable_path).exists():
            pytest.skip("Chromium is not installed for patchright")
        browser = await playwright.chromium.launch(channel="chromium", headless=True)
        try:
            yield browser
        finally:
            await browser.close()


async def _hub_link(rig: Rig) -> str:
    """The link the desktop issues for the hub: the page, the desktop's key and the hub token."""
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{rig.webui_port}") as desktop:
        issued = await desktop.post(_ISSUE, json={"purpose": MOBILE_HUB_LIST_PURPOSE})
    assert issued.status_code == 200
    link = issued.json()["data"]["mobileUrl"]
    assert isinstance(link, str)
    return link


async def _open_hub(rig: Rig) -> tuple[E2EEBrowser, str]:
    """The phone follows the hub link: a session pinned to the desktop's key, and the hub token."""
    link = await _hub_link(rig)
    secrets = parse_qs(urlsplit(link).fragment)

    landing = await rig.phone.get(link)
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


def _reach(token: str) -> Reach:
    """What a token is for."""
    parsed = parse_pairing_token(token)
    assert parsed is not None
    return parsed["purpose"], parsed["chat_id"]


def _issued(body: object) -> tuple[str, Reach]:
    """The token an answer carries and what it is for."""
    assert isinstance(body, dict) and isinstance(body["data"], dict), body
    token = body["data"]["token"]
    assert isinstance(token, str)
    return token, _reach(token)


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


# What a phone page does after the hub link: open the hub, enter a chat (a control token, kept in the tab's storage and
# renewed there), take the chat over in a browser, and meanwhile try what a stolen control token would try.
_PHONE_FLOW = """
async ({ chat, other }) => {
  const { getMobilePairToken, refreshMobilePairToken, remoteAccessService: pairing, storeMobilePairToken } = window.__phone;
  const refused = async (call) => {
    try {
      await call();
      return 'allowed';
    } catch (error) {
      return String(error instanceof Error ? error.message : error);
    }
  };
  const hub = getMobilePairToken();
  const control = (await pairing.createPairingToken(chat, 'mobile_hub')).token;
  storeMobilePairToken(control);
  const renewed = await refreshMobilePairToken();
  const takeover = (await pairing.createPairingToken(chat, 'browser_takeover')).token;
  return {
    hub,
    control,
    renewed,
    takeover,
    refused: [
      await refused(() => pairing.createPairingToken(undefined, 'mobile_hub_list')),
      await refused(() => pairing.createPairingToken(other, 'browser_takeover')),
      await refused(() => pairing.createPairingToken(chat, 'mobile_hub')),
    ],
    hash: window.location.hash,
  };
}
"""


@pytest.mark.e2e
async def test_the_web_apps_own_phone_code_goes_from_the_hub_to_a_takeover_link_through_the_relay(
    phone_rig: Rig, chromium: Browser
) -> None:
    page = await chromium.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    await page.goto(await _hub_link(phone_rig))
    # Patchright evaluates in an isolated world by default, where the page's own globals (the phone code) do not exist.
    flow = await page.evaluate(_PHONE_FLOW, {"chat": _EXISTING, "other": _OTHER}, isolated_context=False)

    assert errors == []
    assert [_reach(flow[name]) for name in ("hub", "control", "renewed", "takeover")] == [
        (MOBILE_HUB_LIST_PURPOSE, None),
        (MOBILE_HUB_CONTROL_PURPOSE, _EXISTING),
        (MOBILE_HUB_CONTROL_PURPOSE, _EXISTING),
        (BROWSER_TAKEOVER_PURPOSE, _EXISTING),
    ]
    assert flow["refused"] == ["Mobile API failed: 403"] * 3
    # The address keeps the desktop's key (a reload still opens a session) and no longer holds the token.
    assert "e2ee=" in flow["hash"]
    assert "pair=" not in flow["hash"]

    seen = bytes(phone_rig.tap.captured)
    assert _ISSUE.encode() in seen, "the tap saw nothing of the exchange"
    for name in ("hub", "control", "renewed", "takeover"):
        assert flow[name].encode() not in seen
