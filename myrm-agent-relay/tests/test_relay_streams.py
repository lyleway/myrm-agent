"""Streaming through the relay: pass-through, backpressure, disconnects, resets, timeouts and limits."""

from __future__ import annotations

import asyncio
import contextlib

import httpx
import pytest

from myrm_agent_relay.protocol import MAX_CHUNK, WINDOW, Kind

from harness import FakeDaemon, routing_cookie, running_relay, start_stream


async def test_chunks_reach_the_phone_as_the_desktop_produces_them() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response, stream = await start_stream(phone, daemon, "/events", [("content-type", "text/event-stream")])
            received: list[bytes] = []
            iterator = response.aiter_raw()
            for index in range(3):
                await daemon.send(Kind.DATA, stream, f"event-{index}\n\n".encode())
                received.append(await asyncio.wait_for(anext(iterator), 5))
            await daemon.send(Kind.END, stream)
            assert [chunk for chunk in received if chunk] == [b"event-0\n\n", b"event-1\n\n", b"event-2\n\n"]
            await response.aclose()
        await daemon.close()


async def test_a_phone_that_does_not_read_stops_the_desktop_and_reading_resumes_it() -> None:
    attempted = 64 * 1024 * 1024
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response, stream = await start_stream(phone, daemon, "/big")
            sent = 0
            allowance = WINDOW
            seen = 0

            async def credit_beyond(previous: int) -> None:
                await daemon.wait_for(lambda: daemon.credit.get(stream, 0) > previous)

            async def produce() -> None:
                nonlocal sent, allowance, seen
                while sent < attempted:
                    if allowance < MAX_CHUNK:
                        await credit_beyond(seen)
                        allowance += daemon.credit[stream] - seen
                        seen = daemon.credit[stream]
                        continue
                    await daemon.send(Kind.DATA, stream, b"y" * MAX_CHUNK)
                    sent += MAX_CHUNK
                    allowance -= MAX_CHUNK
                await daemon.send(Kind.END, stream)

            producer = asyncio.create_task(produce())
            previous = -1
            while sent != previous:
                previous = sent
                await asyncio.sleep(0.5)
            # Nobody reads, so the desktop is stopped by the socket buffers plus one window, far below what it wanted.
            assert WINDOW <= sent < attempted
            assert not producer.done()
            delivered = 0
            async for chunk in response.aiter_raw():
                delivered += len(chunk)
            await producer
            assert delivered == attempted
            await response.aclose()
        await daemon.close()


async def test_a_desktop_that_ignores_credit_is_cut_off() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response, stream = await start_stream(phone, daemon, "/big")
            # Nobody reads on the phone, so once its socket buffers are full the relay holds what the desktop sends.
            with contextlib.suppress(Exception):
                for _ in range(1000):
                    await daemon.send(Kind.DATA, stream, b"z" * MAX_CHUNK)
            await daemon.wait_for(lambda: stream in daemon.resets)
            assert daemon.resets[stream].code == "protocol"
            await response.aclose()
        await daemon.close()


async def test_the_desktop_is_told_when_the_phone_hangs_up() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response, stream = await start_stream(phone, daemon, "/events")
            await daemon.send(Kind.DATA, stream, b"first")
            assert await anext(response.aiter_raw()) == b"first"
            await response.aclose()
            await daemon.wait_for(lambda: stream in daemon.resets)
            assert daemon.resets[stream].code == "cancelled"
        await daemon.close()


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("forbidden", 403),
        ("timeout", 504),
        ("busy", 503),
        ("too_large", 413),
        ("upstream_failed", 502),
        ("anything-else", 502),
    ],
)
async def test_a_reset_before_the_head_maps_to_a_status(code: str, status: int) -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            stream, _ = await daemon.next_open()
            await daemon.reset(stream, code)
            response = await request
        assert response.status_code == status
        await daemon.close()


async def test_a_reset_after_the_head_ends_the_body() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/events", headers=routing_cookie(daemon.device_id)))
            stream, _ = await daemon.next_open()
            await daemon.head(stream, 200)
            await daemon.send(Kind.DATA, stream, b"partial")
            await daemon.reset(stream)
            response = await request
        assert response.status_code == 200
        assert response.content == b"partial"
        await daemon.close()


async def test_a_desktop_that_does_not_answer_in_time_costs_a_gateway_timeout() -> None:
    async with running_relay(head_timeout_seconds=0.3) as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            response = await phone.get("/mobile", headers=routing_cookie(daemon.device_id))
        assert response.status_code == 504
        await daemon.wait_for(lambda: daemon.resets)
        assert next(iter(daemon.resets.values())).code == "timeout"
        await daemon.close()


async def test_a_stream_that_goes_quiet_is_ended_and_the_desktop_told() -> None:
    async with running_relay(idle_timeout_seconds=0.3) as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/events", headers=routing_cookie(daemon.device_id)))
            stream, _ = await daemon.next_open()
            await daemon.head(stream, 200)
            await daemon.send(Kind.DATA, stream, b"only")
            response = await request
        assert response.content == b"only"
        await daemon.wait_for(lambda: stream in daemon.resets)
        assert daemon.resets[stream].code == "timeout"
        await daemon.close()


async def test_a_device_serves_only_as_many_exchanges_as_the_limit_allows() -> None:
    async with running_relay(max_streams_per_device=2) as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            held = [
                asyncio.create_task(phone.get("/events", headers=routing_cookie(daemon.device_id))) for _ in range(2)
            ]
            await daemon.wait_for(lambda: len(daemon.opened) == 2)
            refused = await phone.get("/events", headers=routing_cookie(daemon.device_id))
            assert refused.status_code == 503
            assert refused.headers["retry-after"] == "2"
            for stream in list(daemon.opened):
                await daemon.respond(stream, 200)
            await asyncio.gather(*held)
        await daemon.close()


async def test_finished_exchanges_stop_counting_against_the_limit() -> None:
    async with running_relay(max_streams_per_device=2) as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            for _ in range(5):
                request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
                stream, _ = await daemon.next_open()
                await daemon.respond(stream, 200, body=b"ok")
                assert (await request).status_code == 200
        device = relay.app.hub.get(daemon.device_id)
        assert device is not None
        await daemon.wait_for(lambda: device.active_exchanges == 0)
        await daemon.close()


async def test_the_relay_as_a_whole_has_a_limit_too() -> None:
    async with running_relay(max_streams_total=1) as relay:
        first, second = await FakeDaemon.connect(relay), await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            held = asyncio.create_task(phone.get("/events", headers=routing_cookie(first.device_id)))
            await first.wait_for(lambda: first.opened)
            refused = await phone.get("/events", headers=routing_cookie(second.device_id))
            assert refused.status_code == 503
            await first.respond(next(iter(first.opened)), 200)
            await held
        await first.close()
        await second.close()


async def test_exchanges_fail_at_once_when_the_desktop_disconnects() -> None:
    async with running_relay() as relay:
        daemon = await FakeDaemon.connect(relay)
        async with httpx.AsyncClient(base_url=relay.base_url) as phone:
            request = asyncio.create_task(phone.get("/mobile", headers=routing_cookie(daemon.device_id)))
            await daemon.next_open()
            await daemon.close()
            response = await asyncio.wait_for(request, 5)
        assert response.status_code == 502
        assert relay.app.hub.active_exchanges == 0
