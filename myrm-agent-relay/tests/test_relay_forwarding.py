"""What crosses the relay unchanged and what is stripped: requests toward the desktop, responses toward the phone."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from myrm_agent_relay.protocol import WINDOW

from harness import FakeDaemon, routing_cookie, running_relay


async def _answer(
    daemon: FakeDaemon, *, status: int = 200, headers: list[tuple[str, str]] | None = None, body: bytes = b""
) -> None:
    stream, _ = await daemon.next_open()
    await daemon.respond(stream, status, headers, body)


async def test_a_request_reaches_the_desktop_with_its_target_intact_and_without_hop_by_hop_headers() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(
                phone.get(
                    "/api/v1/chats/a%2Fb/messages?x=%20y&z=1",
                    headers={
                        "cookie": f"myrm_device={daemon.device_id}; NEXT_LOCALE=zh",
                        "connection": "keep-alive, x-private",
                        "x-private": "1",
                        "x-e2ee-session": "session-id",
                        "accept": "application/json",
                    },
                )
            )
            stream, opened = await daemon.next_open()
            await daemon.respond(stream, 200, [("content-type", "text/plain")], b"ok")
            response = await request
        assert response.text == "ok"
        assert opened.method == "GET"
        assert opened.target == "/api/v1/chats/a%2Fb/messages?x=%20y&z=1"
        assert opened.peer == "127.0.0.1"
        names = {name for name, _ in opened.headers}
        assert {"x-e2ee-session", "accept", "cookie"} <= names
        assert "connection" not in names
        assert "x-private" not in names  # named by Connection, so it describes only the phone's hop
        assert "myrm_device" not in dict(opened.headers)["cookie"]
        assert dict(opened.headers)["cookie"] == "NEXT_LOCALE=zh"
        await daemon.close()


async def test_a_body_is_forwarded_in_order_and_ended() -> None:
    payload = bytes(range(256)) * 4000
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(
                phone.post("/api/v1/x", content=payload, headers=routing_cookie(daemon.device_id))
            )
            stream, _ = await daemon.next_open()
            # The relay may only send what the desktop has granted, so the desktop tops the credit up as it reads.
            async with asyncio.timeout(10):
                while stream not in daemon.ended:
                    await daemon.grant(stream, WINDOW)
                    await asyncio.sleep(0.01)
            await daemon.respond(stream, 201)
            response = await request
        assert response.status_code == 201
        assert bytes(daemon.body[stream]) == payload
        await daemon.close()


async def test_the_relay_stops_sending_a_body_when_the_desktop_withholds_credit() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url, timeout=30) as phone:
            request = asyncio.create_task(
                phone.post("/api/v1/x", content=b"x" * (WINDOW * 3), headers=routing_cookie(daemon.device_id))
            )
            stream, _ = await daemon.next_open()
            await daemon.wait_for(lambda: len(daemon.body.get(stream, b"")) == WINDOW)
            await asyncio.sleep(0.2)
            assert len(daemon.body[stream]) == WINDOW
            assert stream not in daemon.ended
            await daemon.reset(stream)
            await request
        await daemon.close()


async def test_response_status_headers_and_body_pass_through() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            await _answer(
                daemon,
                status=203,
                headers=[("content-type", "text/html"), ("x-thing", "1"), ("set-cookie", "NEXT_LOCALE=en; Path=/")],
                body=b"<p>hi</p>",
            )
            response = await request
        assert response.status_code == 203
        assert response.text == "<p>hi</p>"
        assert response.headers["x-thing"] == "1"
        assert response.headers["set-cookie"] == "NEXT_LOCALE=en; Path=/"
        await daemon.close()


async def test_a_response_cannot_move_the_phone_to_another_device_or_smuggle_hop_by_hop_headers() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            await _answer(
                daemon,
                headers=[
                    ("set-cookie", "myrm_device=other-device-id-xxxxxxxx; Path=/"),
                    ("upgrade", "websocket"),
                    ("keep-alive", "timeout=9"),
                ],
                body=b"x",
            )
            response = await request
        assert "myrm_device" not in response.headers.get("set-cookie", "")
        assert "upgrade" not in response.headers
        assert "keep-alive" not in response.headers
        await daemon.close()


@pytest.mark.parametrize(
    ("status", "headers"),
    [(200, [("x-evil", "a\r\nset-cookie: x=1")]), (200, [("bad name", "v")]), (101, [])],
    ids=["header-splitting", "bad-header-name", "interim-status"],
)
async def test_an_unusable_response_head_becomes_a_bad_gateway(status: int, headers: list[tuple[str, str]]) -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            await _answer(daemon, status=status, headers=headers, body=b"x")
            response = await request
        assert response.status_code == 502
        assert "x-evil" not in response.headers
        await daemon.close()


async def test_a_head_request_gets_headers_without_a_body() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.head("/mobile", headers=routing_cookie(daemon.device_id)))
            stream, opened = await daemon.next_open()
            await daemon.respond(stream, 200, [("content-length", "9")])
            response = await request
        assert opened.method == "HEAD"
        assert response.headers["content-length"] == "9"
        assert response.content == b""
        await daemon.close()
