"""A phone uses this desktop through a real relay, with a tap in front of the relay recording every byte it could see.

Everything between the phone and the local WebUI is real: the relay application, this desktop's connector and its
policy, the E2EE middleware with real handshakes, and loopback sockets. The only stand-in is the local WebUI itself,
a small app that serves the production remote-access routes plus a few test routes. The tap sits where a hosting
provider's packet capture would sit, so "the relay sees only ciphertext" is checked against bytes, not against a
description of them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.middleware.e2ee import E2EEMiddleware
from app.remote_access.e2ee import (
    E2EE_PAIR_CIPHERTEXT_HEADER,
    E2EE_SESSION_HEADER,
    b64url_decode,
    b64url_encode,
    load_or_create_daemon_keypair,
)
from app.remote_access.pairing import MOBILE_HUB_LIST_PURPOSE, create_pairing_token
from app.remote_access.relay import LinkState, RelayManager
from app.remote_access.trust_zone import TrustZone
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.minimal_app import build_minimal_app
from tests.support.relay_rig import FAST_BACKOFF, STEP_SECONDS, RecordingTap, real_relay, serve_asgi

_SECRET = "the-chat-text-nobody-but-the-phone-may-read"
_SESSIONS = "/api/v1/remote-access/mobile/sessions"
_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"
_DATA = "/api/v1/chats/demo/data"
_ECHO = "/api/v1/chats/demo/echo"
_EVENTS = "/api/v1/chats/demo/events"


@pytest.fixture(autouse=True)
def _local_remote_webui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    get_deploy_mode.cache_clear()
    from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing

    _reset_capabilities_cache_for_testing()
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


class _RemoteExposedZone:
    """Stands in for the admission layer; what it does for relayed requests has its own tests in test_trust_zone."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {})["trust_zone"] = TrustZone.REMOTE_EXPOSED.value
        await self.app(scope, receive, send)


def _local_webui(release: asyncio.Event) -> FastAPI:
    app = build_minimal_app("remote_access")

    @app.get("/mobile", response_class=HTMLResponse)
    async def _page() -> str:
        return "<html><body>mobile page</body></html>"

    @app.get(_DATA)
    async def _data() -> dict[str, str]:
        return {"secret": _SECRET}

    @app.post(_ECHO)
    async def _echo(request: Request) -> dict[str, object]:
        payload = await request.json()
        blob = payload["blob"]
        return {"secret": _SECRET, "sha256": hashlib.sha256(blob.encode()).hexdigest(), "blob": blob}

    @app.get(_EVENTS)
    async def _events() -> StreamingResponse:
        async def parts() -> AsyncIterator[bytes]:
            yield f'data: {{"n": 1, "text": "{_SECRET}-1"}}\n\n'.encode()
            await release.wait()
            for number in (2, 3):
                yield f'data: {{"n": {number}, "text": "{_SECRET}-{number}"}}\n\n'.encode()

        return StreamingResponse(parts(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    app.add_middleware(_RemoteExposedZone)
    app.add_middleware(E2EEMiddleware)
    return app


@dataclass(slots=True)
class Rig:
    phone: httpx.AsyncClient
    tap: RecordingTap
    release: asyncio.Event
    manager: RelayManager
    device_id: str
    webui_port: int

    @property
    def captured(self) -> bytes:
        return bytes(self.tap.captured)


@pytest.fixture
async def rig(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Rig]:
    release = asyncio.Event()
    async with (
        serve_asgi(_local_webui(release)) as webui_port,
        real_relay() as relay_port,
        RecordingTap(relay_port) as tap,
    ):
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
        async with asyncio.timeout(STEP_SECONDS):
            while manager.status().state is not LinkState.CONNECTED:
                await asyncio.sleep(0.01)
        status = manager.status()
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{tap.port}", follow_redirects=True) as phone:
            try:
                yield Rig(phone, tap, release, manager, status.device_id, webui_port)
            finally:
                release.set()
                await manager.shutdown()


async def _land(rig: Rig) -> None:
    """Open the link the way a scanned QR does: the relay's landing page sets the routing cookie, then forwards."""
    response = await rig.phone.get(f"/d/{rig.device_id}/mobile")
    assert response.status_code == 200
    assert "mobile page" in response.text


async def _handshake(rig: Rig) -> E2EEBrowser:
    handshake, hello = E2EEBrowser.begin(load_or_create_daemon_keypair().public_key)
    response = await rig.phone.post(_HANDSHAKE, json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)})
    assert response.status_code == 200
    return E2EEBrowser.finish(handshake, b64url_decode(response.json()["data"]["msg"]))


async def test_pages_and_the_handshake_pass_through_the_relay_and_a_sealed_exchange_decrypts(rig: Rig) -> None:
    await _land(rig)
    browser = await _handshake(rig)

    response = await rig.phone.get(_DATA, headers={E2EE_SESSION_HEADER: browser.session_id})

    assert response.status_code == 200
    assert browser.open_json("GET", _DATA, response.content) == {"secret": _SECRET}


async def test_the_pairing_token_and_the_answers_cross_the_relay_only_as_ciphertext(rig: Rig) -> None:
    pair_token = create_pairing_token(chat_id=None, purpose=MOBILE_HUB_LIST_PURPOSE)
    await _land(rig)
    browser = await _handshake(rig)

    sessions = await rig.phone.get(
        _SESSIONS,
        headers={
            E2EE_SESSION_HEADER: browser.session_id,
            E2EE_PAIR_CIPHERTEXT_HEADER: browser.pair_header("GET", _SESSIONS, pair_token),
        },
    )
    data = await rig.phone.get(_DATA, headers={E2EE_SESSION_HEADER: browser.session_id})

    assert sessions.status_code == 200
    assert browser.open_json("GET", _SESSIONS, sessions.content)["success"] is True  # type: ignore[index]
    assert browser.open_json("GET", _DATA, data.content) == {"secret": _SECRET}
    seen = rig.captured
    # The tap saw the traffic (routing metadata is visible by design) and none of what the phone protects.
    assert b"/api/v1/chats/demo/data" in seen
    assert E2EE_SESSION_HEADER.lower().encode() in seen.lower()
    for private in (_SECRET.encode(), pair_token.encode(), b"activeSessions"):
        assert private not in seen


async def test_a_large_sealed_body_goes_in_and_comes_back_intact_and_unreadable_to_the_relay(rig: Rig) -> None:
    blob = "".join(chr(97 + number % 26) for number in range(400_000))
    await _land(rig)
    browser = await _handshake(rig)

    response = await rig.phone.post(
        _ECHO,
        headers=dict(browser.headers()),
        content=browser.body("POST", _ECHO, {"blob": blob}),
    )

    assert response.status_code == 200
    echoed = browser.open_json("POST", _ECHO, response.content)
    assert echoed["blob"] == blob  # type: ignore[index]
    assert echoed["sha256"] == hashlib.sha256(blob.encode()).hexdigest()  # type: ignore[index]
    assert _SECRET.encode() not in rig.captured
    assert blob[:200].encode() not in rig.captured


async def test_an_event_stream_arrives_event_by_event_sealed_while_the_stream_is_still_open(rig: Rig) -> None:
    await _land(rig)
    browser = await _handshake(rig)
    first = ""

    async with rig.phone.stream("GET", _EVENTS, headers={E2EE_SESSION_HEADER: browser.session_id}) as response:
        assert response.status_code == 200
        received = b""
        async for chunk in response.aiter_raw():
            received += chunk
            if not first and received.endswith(b"\n\n"):
                first = received.decode()
                # The local app is still waiting for this: the first event reached the phone before the stream ended.
                rig.release.set()
        body = received

    events = browser.open_events("GET", _EVENTS, body)
    assert [json.loads(event.removeprefix("data: "))["text"] for event in events] == [
        f"{_SECRET}-1",
        f"{_SECRET}-2",
        f"{_SECRET}-3",
    ]
    assert first and _SECRET not in first
    assert _SECRET.encode() not in rig.captured


@pytest.mark.parametrize(
    "request_path",
    [
        _DATA,
        "/api/v1/chats/demo/data?x=1",
        "/api/v1/remote-access/mobile/spawn-options",
    ],
)
async def test_an_api_call_that_is_not_sealed_never_reaches_the_local_app(rig: Rig, request_path: str) -> None:
    await _land(rig)

    response = await rig.phone.get(request_path)

    assert response.status_code == 403
    assert _SECRET not in response.text


@pytest.mark.parametrize(
    "request_path",
    [
        "/api/v1/agents",
        "/api/v1/remote-access/tunnel/start",
        "/api/v1/remote-access/relay",
        "/mobile/%2e%2e/api/v1/agents",
    ],
)
async def test_what_the_mobile_surface_does_not_include_is_refused_by_the_desktop(rig: Rig, request_path: str) -> None:
    await _land(rig)
    browser = await _handshake(rig)

    response = await rig.phone.get(request_path, headers={E2EE_SESSION_HEADER: browser.session_id})

    assert response.status_code == 403


async def test_the_link_the_desktop_issues_pairs_a_phone_through_the_relay_and_its_secrets_stay_off_the_wire(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The QR flow end to end: the desktop issues a link, the phone follows it and pairs with what is in its fragment."""
    monkeypatch.setattr("app.remote_access.relay.manager._manager", rig.manager)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{rig.webui_port}") as desktop:
        issued = await desktop.post("/api/v1/remote-access/pairing-token", json={"purpose": MOBILE_HUB_LIST_PURPOSE})
    assert issued.status_code == 200
    link = issued.json()["data"]["mobileUrl"]

    parts = urlsplit(link)
    assert parts.path == f"/d/{rig.device_id}/mobile"
    assert parts.query == ""
    secrets = parse_qs(parts.fragment)
    pair_token, desktop_key = secrets["pair"][0], secrets["e2ee"][0]

    # Following the link: a client never sends the fragment, so the relay is asked for the page and nothing else.
    landing = await rig.phone.get(link)
    assert landing.status_code == 200
    assert "mobile page" in landing.text
    # The desktop's key comes from the link, not from the relay: the handshake is pinned to it.
    handshake, hello = E2EEBrowser.begin(b64url_decode(desktop_key))
    ready = await rig.phone.post(_HANDSHAKE, json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)})
    browser = E2EEBrowser.finish(handshake, b64url_decode(ready.json()["data"]["msg"]))
    sessions = await rig.phone.get(
        _SESSIONS,
        headers={
            E2EE_SESSION_HEADER: browser.session_id,
            E2EE_PAIR_CIPHERTEXT_HEADER: browser.pair_header("GET", _SESSIONS, pair_token),
        },
    )

    assert browser.open_json("GET", _SESSIONS, sessions.content)["success"] is True  # type: ignore[index]
    seen = rig.captured
    assert b"/mobile" in seen
    for private in (pair_token.encode(), desktop_key.encode(), b"activeSessions"):
        assert private not in seen


async def test_the_pairing_token_in_a_url_is_refused_and_never_reaches_the_local_app(rig: Rig) -> None:
    await _land(rig)

    response = await rig.phone.get("/mobile?pair=somepairingtoken")

    assert response.status_code == 403
    assert "mobile page" not in response.text
