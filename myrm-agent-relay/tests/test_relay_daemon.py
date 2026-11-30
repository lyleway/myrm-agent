"""What a daemon may do on its socket: authenticate, take over a device id, and break the protocol."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from myrm_agent_relay.hub import REPLACED_CLOSE_CODE
from myrm_agent_relay.protocol import MAX_MESSAGE_BYTES, SUBPROTOCOL, Frame, Kind, encode

from harness import TOKEN, FakeDaemon, new_device_id, routing_cookie, running_relay


async def _rejected(url: str, *, headers: dict[str, str], subprotocols: list[str] | None) -> int:
    with pytest.raises(InvalidStatus) as caught:
        async with connect(
            url,
            additional_headers=headers,
            subprotocols=subprotocols,  # type: ignore[arg-type]
            max_size=MAX_MESSAGE_BYTES,
            open_timeout=5,
        ):
            pass
    return caught.value.response.status_code


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token-wrong-token-wrong-token"},
        {"Authorization": TOKEN},
        {"Authorization": "Basic abc"},
    ],
    ids=["no-credential", "wrong-token", "not-a-bearer", "wrong-scheme"],
)
async def test_a_daemon_without_a_valid_token_is_refused_at_the_upgrade(headers: dict[str, str]) -> None:
    async with running_relay() as relay:
        status = await _rejected(
            f"{relay.daemon_url}?device={new_device_id()}", headers=headers, subprotocols=[SUBPROTOCOL]
        )
    assert status == 403


@pytest.mark.parametrize("query", ["", "?device=short", "?device=" + "x" * 80])
async def test_a_daemon_needs_a_plausible_device_id(query: str) -> None:
    async with running_relay() as relay:
        status = await _rejected(
            f"{relay.daemon_url}{query}", headers={"Authorization": f"Bearer {TOKEN}"}, subprotocols=[SUBPROTOCOL]
        )
    assert status == 403


async def test_sockets_are_only_served_on_the_daemon_path() -> None:
    async with running_relay() as relay:
        status = await _rejected(
            f"ws://127.0.0.1:{relay.port}/v1/other?device={new_device_id()}",
            headers={"Authorization": f"Bearer {TOKEN}"},
            subprotocols=[SUBPROTOCOL],
        )
    assert status == 403


async def test_a_daemon_must_speak_this_protocol_version() -> None:
    async with running_relay() as relay:
        status = await _rejected(
            f"{relay.daemon_url}?device={new_device_id()}",
            headers={"Authorization": f"Bearer {TOKEN}"},
            subprotocols=["myrm-relay.v0"],
        )
    assert status == 403


async def test_repeated_failures_lock_the_client_out_even_with_the_right_token() -> None:
    async with running_relay() as relay:
        url = f"{relay.daemon_url}?device={new_device_id()}"
        for _ in range(10):
            await _rejected(url, headers={"Authorization": "Bearer nope"}, subprotocols=[SUBPROTOCOL])
        status = await _rejected(url, headers={"Authorization": f"Bearer {TOKEN}"}, subprotocols=[SUBPROTOCOL])
    assert status == 403


async def test_a_second_connection_for_a_device_replaces_the_first() -> None:
    async with running_relay() as relay:
        device_id = new_device_id()
        first = await FakeDaemon.connect(relay, device_id)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            pending = asyncio.create_task(phone.get("/events", headers=routing_cookie(device_id)))
            await first.next_open()
            second = await FakeDaemon.connect(relay, device_id)
            response = await asyncio.wait_for(pending, 5)
            assert response.status_code == 502
            await asyncio.wait_for(first.socket.wait_closed(), 5)
            assert first.socket.close_code == REPLACED_CLOSE_CODE
            # Requests now go to the newest connection.
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(device_id)))
            stream, _ = await second.next_open()
            await second.respond(stream, 200, body=b"from second")
            assert (await request).text == "from second"
        await second.close()


async def test_a_daemon_that_opens_an_exchange_is_disconnected() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        await daemon.socket.send(encode(Frame(Kind.OPEN, 1, b"{}")))
        await asyncio.wait_for(daemon.socket.wait_closed(), 5)
        assert daemon.socket.close_code == 1002


async def test_a_daemon_that_sends_text_is_disconnected() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        await daemon.socket.send("hello")
        await asyncio.wait_for(daemon.socket.wait_closed(), 5)
        assert daemon.socket.close_code == 1003


async def test_a_daemon_that_sends_a_malformed_head_is_disconnected() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            stream, _ = await daemon.next_open()
            await daemon.send(Kind.HEAD, stream, b"not json")
            await asyncio.wait_for(daemon.socket.wait_closed(), 5)
            assert daemon.socket.close_code == 1002
            assert (await request).status_code == 502


async def test_frames_for_exchanges_that_already_ended_are_ignored() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        await daemon.send(Kind.DATA, 999, b"late")
        await daemon.send(Kind.END, 999)
        await daemon.grant(999, 10)
        await daemon.reset(999)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            stream, _ = await daemon.next_open()
            await daemon.respond(stream, 200, body=b"still serving")
            assert (await request).text == "still serving"
        await daemon.close()


async def test_a_phone_cannot_open_a_socket_through_the_relay() -> None:
    async with running_relay() as relay:
        with pytest.raises(InvalidStatus) as caught:
            async with connect(f"ws://127.0.0.1:{relay.port}/ws/stt/session", open_timeout=5):
                pass
        assert caught.value.response.status_code == 403


async def test_stopping_the_relay_closes_the_daemon_sockets_cleanly() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
    await asyncio.wait_for(daemon.socket.wait_closed(), 5)
    # A going-away or restart code (uvicorn sends 1012), not an abnormal drop: the daemon knows to reconnect.
    assert daemon.socket.close_code in {1001, 1012}
