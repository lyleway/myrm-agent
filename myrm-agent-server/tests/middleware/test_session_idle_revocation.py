"""A revoked WebUI session must not be signed again by a request that was already running when it was revoked.

The app runs the layers a remote request meets in production order, outermost first: AuthMiddleware admits the request from its
session cookie, then SessionIdleMiddleware slides the cookie's idle window as the response leaves. Revoking sessions is a
rotation of the session signing key, so a cookie signed under the old key is dead the moment the key changes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from http.cookies import Morsel, SimpleCookie
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.middleware.auth import AuthMiddleware
from app.middleware.session_idle import SessionIdleMiddleware
from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing
from app.services.webui import admin_store
from app.services.webui import session as session_module
from app.services.webui.passwords import hash_password
from app.services.webui.protection_store import set_password_protection_enabled
from app.services.webui.session import (
    REMOTE_IDLE_TTL_SECONDS,
    SESSION_COOKIE_NAME,
    create_session_value,
    parse_session_value,
    rotate_session_signing_key,
)
from tests.support.sealed_phone import TUNNEL_HOST


@pytest.fixture(autouse=True)
def _remote_webui_with_a_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    # Remote mode turns the auth audit on, and its default file lives in the working directory.
    monkeypatch.setattr("app.middleware.auth_audit.AUDIT_LOG_FILE", tmp_path / "logs" / "auth_audit.jsonl")
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()
    admin_store.save_admin("admin", hash_password("Str0ng!Pass"))
    set_password_protection_enabled(True)
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


def _build_app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/ping")
    async def ping() -> JSONResponse:
        return JSONResponse({"ok": True})

    @app.post("/api/v1/revoke-while-running")
    async def revoke_while_running() -> JSONResponse:
        rotate_session_signing_key()  # a revocation lands while this request is still being handled
        return JSONResponse({"ok": True})

    @app.post("/api/v1/upload")
    async def upload(request: Request) -> JSONResponse:
        return JSONResponse({"bytes": len(await request.body())})

    app.add_middleware(SessionIdleMiddleware)
    app.add_middleware(AuthMiddleware)  # added last, so it is the outer layer and runs first
    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_build_app(), client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as test_client:
        yield test_client


def _browser(cookie: str, *, remote: bool) -> dict[str, str]:
    """Headers of a browser that holds ``cookie``; a remote one reaches the server through a quick tunnel."""
    headers = {"Cookie": f"{SESSION_COOKIE_NAME}={cookie}"}
    return {**TUNNEL_HOST, **headers} if remote else headers


def _renewed_session_cookie(response: httpx.Response) -> Morsel[str] | None:
    """The session cookie the response asks the browser to store, if any."""
    jar = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        jar.load(header)
    return jar.get(SESSION_COOKIE_NAME)


async def _upload_while(client: httpx.AsyncClient, headers: dict[str, str], during: Callable[[], object]) -> httpx.Response:
    """Send a body that stalls half way, run ``during`` while the route still waits for it, then let the body finish."""
    in_flight = asyncio.Event()
    finish = asyncio.Event()

    async def body() -> AsyncIterator[bytes]:
        yield b"{"
        in_flight.set()  # the route is reading the body, so the request is past admission
        await finish.wait()
        yield b"}"

    try:
        async with asyncio.timeout(10):
            upload = asyncio.create_task(client.post("/api/v1/upload", content=body(), headers=headers))
            await in_flight.wait()
            during()
            finish.set()
            response = await upload
    finally:
        finish.set()
    assert response.json() == {"bytes": 2}
    return response


async def test_remote_request_with_a_live_session_slides_the_cookie(client: httpx.AsyncClient) -> None:
    cookie = create_session_value("admin")

    response = await client.get("/api/v1/ping", headers=_browser(cookie, remote=True))

    assert response.status_code == 200
    renewed = _renewed_session_cookie(response)
    assert renewed is not None
    assert parse_session_value(renewed.value, max_idle_seconds=REMOTE_IDLE_TTL_SECONDS) == "admin"
    assert int(renewed["max-age"]) == REMOTE_IDLE_TTL_SECONDS


@pytest.mark.parametrize(
    ("url", "extra_headers", "secure"),
    [
        ("/api/v1/ping", {}, False),
        ("https://localhost/api/v1/ping", {}, True),
        ("/api/v1/ping", {"X-Forwarded-Proto": "https"}, True),
    ],
    ids=["plain-http", "https-scheme", "forwarded-https"],
)
async def test_slid_cookie_is_secure_only_over_https(
    client: httpx.AsyncClient, url: str, extra_headers: dict[str, str], secure: bool
) -> None:
    headers = {**_browser(create_session_value("admin"), remote=True), **extra_headers}

    renewed = _renewed_session_cookie(await client.get(url, headers=headers))

    assert renewed is not None
    assert bool(renewed["secure"]) is secure


async def test_request_from_this_machine_is_not_given_a_cookie(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/ping", headers=_browser(create_session_value("admin"), remote=False))

    assert response.status_code == 200
    assert _renewed_session_cookie(response) is None


async def test_cookie_sent_twice_slides_on_the_copy_admission_accepted(client: httpx.AsyncClient) -> None:
    """Admission goes by the first copy of the cookie, so the renewal check must judge that same copy, not the last one."""
    live = create_session_value("admin")
    headers = {**TUNNEL_HOST, "Cookie": f"{SESSION_COOKIE_NAME}={live}; {SESSION_COOKIE_NAME}=stale-copy"}

    response = await client.get("/api/v1/ping", headers=headers)

    assert response.status_code == 200
    renewed = _renewed_session_cookie(response)
    assert renewed is not None
    assert parse_session_value(renewed.value, max_idle_seconds=REMOTE_IDLE_TTL_SECONDS) == "admin"


async def test_session_revoked_while_the_handler_runs_is_not_signed_again(client: httpx.AsyncClient) -> None:
    cookie = create_session_value("admin")
    headers = _browser(cookie, remote=True)

    response = await client.post("/api/v1/revoke-while-running", headers=headers)

    assert response.status_code == 200
    assert _renewed_session_cookie(response) is None
    assert (await client.get("/api/v1/ping", headers=headers)).status_code == 401


async def test_session_revoked_while_the_request_body_is_pending_is_not_signed_again(client: httpx.AsyncClient) -> None:
    cookie = create_session_value("admin")
    headers = _browser(cookie, remote=True)

    response = await _upload_while(client, headers, rotate_session_signing_key)

    assert response.status_code == 200
    assert _renewed_session_cookie(response) is None
    assert (await client.get("/api/v1/ping", headers=headers)).status_code == 401


async def test_request_that_outlasts_the_idle_window_still_slides_a_live_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = SimpleNamespace(now=1_800_000_000)
    monkeypatch.setattr(session_module, "time", SimpleNamespace(time=lambda: clock.now))
    cookie = create_session_value("admin")

    def outlast_the_idle_window() -> None:
        clock.now += REMOTE_IDLE_TTL_SECONDS + 60

    response = await _upload_while(client, _browser(cookie, remote=True), outlast_the_idle_window)

    assert response.status_code == 200
    # The cookie the request came with has gone idle by the time it finishes, yet the session was never revoked: it slides.
    assert parse_session_value(cookie, max_idle_seconds=REMOTE_IDLE_TTL_SECONDS) is None
    renewed = _renewed_session_cookie(response)
    assert renewed is not None
    assert parse_session_value(renewed.value, max_idle_seconds=REMOTE_IDLE_TTL_SECONDS) == "admin"
