"""How a phone reaches a device through the relay, and what the relay refuses before the desktop hears of it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from myrm_agent_relay.asgi import RelayApp
from myrm_agent_relay.config import RelayConfig

from harness import TOKEN, FakeDaemon, new_device_id, routing_cookie, running_relay


async def test_landing_sets_the_routing_cookie_and_continues_to_the_page() -> None:
    device_id = new_device_id()
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        response = await phone.get(f"/d/{device_id}/mobile/status/c1?view=live")
    assert response.status_code == 302
    assert response.headers["location"] == "/mobile/status/c1?view=live"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"myrm_device={device_id};")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Secure" not in cookie
    assert response.headers["cache-control"] == "no-store"


async def test_the_routing_cookie_is_secure_when_the_browser_came_in_over_tls() -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        response = await phone.get(f"/d/{new_device_id()}/mobile", headers={"x-forwarded-proto": "https"})
    assert "; Secure" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=Lax" in response.headers["set-cookie"]


async def test_landing_without_a_path_goes_to_the_mobile_surface() -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        response = await phone.get(f"/d/{new_device_id()}")
    assert response.headers["location"] == "/mobile"


@pytest.mark.parametrize("raw", ["//evil.example/x", "///evil.example", "/%2F%2Fevil.example"])
async def test_landing_cannot_be_turned_into_an_open_redirect(raw: str) -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        response = await phone.get(f"/d/{new_device_id()}{raw}")
    location = response.headers["location"]
    assert location.startswith("/")
    assert not location.startswith("//")


async def test_landing_refuses_a_raw_backslash_that_a_browser_would_read_as_a_slash() -> None:
    # Browsers never send one, but a hand-made request can, and ``/\\host`` in a Location header is an open redirect.
    app = RelayApp(RelayConfig(tokens=(TOKEN,)))
    target = f"/d/{new_device_id()}/\\evil.example"
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": target,
        "raw_path": target.encode(),
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1),
    }
    sent: list[dict[str, object]] = []

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    assert sent[0]["status"] == 400
    assert not any(name == b"location" for name, _ in sent[0]["headers"])  # type: ignore[attr-defined]


@pytest.mark.parametrize("device", ["short", "x" * 100, "bad id with spaces!!!!!!!!!!!", ""])
async def test_landing_refuses_ids_that_cannot_be_device_ids(device: str) -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        response = await phone.get(f"/d/{device}/mobile")
    assert response.status_code in {400, 404}
    assert "set-cookie" not in response.headers


async def test_fixed_endpoints() -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        health = await phone.get("/healthz")
        robots = await phone.get("/robots.txt")
    assert (health.status_code, health.text) == (200, "ok")
    assert "Disallow: /" in robots.text


async def test_a_phone_without_a_routing_cookie_is_told_to_use_the_pairing_link() -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        page = await phone.get("/mobile", headers={"accept": "text/html"})
        data = await phone.get("/api/v1/x", headers={"accept": "application/json"})
    assert page.status_code == 404
    assert "pairing link" in page.text
    assert page.headers["content-type"].startswith("text/html")
    assert data.status_code == 404
    assert data.json()["error"] == "no_device"


async def test_error_pages_follow_the_clients_language() -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        page = await phone.get("/mobile", headers={"accept": "text/html", "accept-language": "zh-CN,zh;q=0.9,en;q=0.8"})
    assert "配对链接" in page.text
    assert '<html lang="zh">' in page.text


async def test_an_offline_device_gets_a_retryable_error() -> None:
    async with running_relay() as relay, httpx.AsyncClient(base_url=relay.base_url) as phone:
        response = await phone.get("/mobile", headers=routing_cookie(new_device_id()))
    assert response.status_code == 502
    assert response.headers["retry-after"] == "5"


async def test_a_method_the_relay_does_not_carry_is_refused() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response = await phone.request("TRACE", "/mobile", headers=routing_cookie(daemon.device_id))
        assert response.status_code == 405
        assert not daemon.opened
        await daemon.close()


async def test_oversized_request_headers_are_refused_before_the_desktop_hears_of_them() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response = await phone.get("/mobile", headers={**routing_cookie(daemon.device_id), "x-big": "a" * 20_000})
        assert response.status_code == 400
        assert not daemon.opened
        await daemon.close()


async def test_a_declared_body_over_the_limit_is_refused_without_opening_an_exchange() -> None:
    async with running_relay(max_request_bytes=1000) as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response = await phone.post("/api/v1/x", content=b"x" * 2000, headers=routing_cookie(daemon.device_id))
        assert response.status_code == 413
        assert not daemon.opened
        await daemon.close()


async def test_a_streamed_body_over_the_limit_is_cut_and_the_desktop_is_told() -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(40):
            yield b"x" * 100
            await asyncio.sleep(0)

    async with running_relay(max_request_bytes=1000) as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response = await phone.post("/api/v1/x", content=chunks(), headers=routing_cookie(daemon.device_id))
        assert response.status_code == 413
        await daemon.wait_for(lambda: daemon.resets)
        assert next(iter(daemon.resets.values())).code == "too_large"
        await daemon.close()
