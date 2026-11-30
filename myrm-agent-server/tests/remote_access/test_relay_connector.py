"""The outbound link to the relay: how it authenticates, what it reports, when it retries and when it gives up."""

from __future__ import annotations

import asyncio
from http import HTTPStatus

import pytest
from myrm_agent_relay import protocol as wire

from app.remote_access.relay.connector import REPLACED_CLOSE_CODE, Backoff, LinkState
from tests.support.relay_rig import (
    DEVICE_ID,
    FAST_BACKOFF,
    TOKEN,
    FakeRelay,
    WebUI,
    linked,
    relay_end,
    relay_open,
)


async def test_the_connector_presents_its_token_device_id_and_subprotocol(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        await link.reached(LinkState.CONNECTED)

    handshake = fake_relay.handshakes[0]
    assert handshake.path == f"/v1/daemon?device={DEVICE_ID}"
    assert handshake.headers["Authorization"] == f"Bearer {TOKEN}"
    assert handshake.headers["Sec-WebSocket-Protocol"] == wire.SUBPROTOCOL
    assert "Sec-WebSocket-Extensions" not in handshake.headers


async def test_the_connector_reports_connecting_then_connected(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        await link.reached(LinkState.CONNECTED)

    assert [state for state, _ in link.reports][:2] == [LinkState.CONNECTING, LinkState.CONNECTED]


async def test_a_dropped_connection_is_re_established_and_the_failure_stays_visible(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        first = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await first.close(1001)

        await link.reached(LinkState.CONNECTING, "The relay closed the connection")
        second = await fake_relay.connection()

        assert second is not first
        assert len(fake_relay.handshakes) == 2
        await asyncio.sleep(0.05)
        # The reconnected link works: a request still gets an answer.
        await fake_relay.send(relay_open(1, "/mobile/x"))
        await fake_relay.send(relay_end(1))
        head = await fake_relay.frame_of(wire.Kind.HEAD, 1)
        assert wire.parse_head(head.payload).status == 200


async def test_a_token_the_relay_refuses_ends_the_link_for_good(fake_relay: FakeRelay, webui: WebUI) -> None:
    fake_relay.reject_status = HTTPStatus.FORBIDDEN
    async with linked(fake_relay.base_url, webui.port) as link:
        await link.reached(LinkState.FAILED, "rejected")
        await asyncio.wait_for(link.task, 1)
        await asyncio.sleep(0.1)

    assert len(fake_relay.handshakes) == 1
    assert link.reports[-1] == (LinkState.FAILED, "The relay rejected this desktop's token or device id")


async def test_a_newer_desktop_taking_the_device_id_ends_the_link_for_good(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        socket = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await socket.close(REPLACED_CLOSE_CODE)

        await link.reached(LinkState.FAILED, "Another desktop")
        await asyncio.wait_for(link.task, 1)
        await asyncio.sleep(0.1)

    assert len(fake_relay.handshakes) == 1


async def test_a_relay_error_other_than_a_refusal_is_retried(fake_relay: FakeRelay, webui: WebUI) -> None:
    fake_relay.reject_status = HTTPStatus.SERVICE_UNAVAILABLE
    async with linked(fake_relay.base_url, webui.port) as link:
        await link.reached(LinkState.CONNECTING, "HTTP 503")
        await fake_relay.handshaken(3)

        fake_relay.reject_status = None
        await link.reached(LinkState.CONNECTED)
        assert not link.task.done()


async def test_an_unreachable_relay_is_retried_and_the_reason_is_reported(webui: WebUI) -> None:
    async with linked("http://127.0.0.1:1", webui.port) as link:
        await link.reached(LinkState.CONNECTING, "Cannot reach the relay")
        await asyncio.sleep(0.1)
        assert not link.task.done()
        assert not any(state is LinkState.CONNECTED for state, _ in link.reports)


async def test_stopping_the_connector_says_goodbye_as_going_away(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        socket = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        link.task.cancel()
        await fake_relay.closed()

    assert socket.close_code == 1001


async def test_binary_frames_only_a_text_message_closes_the_socket(fake_relay: FakeRelay, webui: WebUI) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        socket = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await socket.send("hello")
        await fake_relay.closed()

    assert socket.close_code == 1003


async def test_a_message_larger_than_the_protocol_allows_closes_the_socket(fake_relay: FakeRelay, webui: WebUI) -> None:
    too_big = bytes([wire.Kind.DATA.value]) + (1).to_bytes(4, "big") + b"x" * (wire.MAX_CHUNK + 1)
    async with linked(fake_relay.base_url, webui.port) as link:
        socket = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await socket.send(too_big)
        await fake_relay.closed()

    assert socket.close_code == 1009


@pytest.mark.parametrize("message", [b"", b"\x01\x00", b"\x63\x00\x00\x00\x01", b"\x01\x00\x00\x00\x01not json"])
async def test_a_malformed_frame_or_request_closes_the_socket(fake_relay: FakeRelay, webui: WebUI, message: bytes) -> None:
    async with linked(fake_relay.base_url, webui.port) as link:
        socket = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await socket.send(message)
        await fake_relay.closed()

    assert socket.close_code == 1002


async def test_a_stream_id_the_relay_reuses_closes_the_socket(fake_relay: FakeRelay, webui: WebUI) -> None:
    async def hang(_scope: object, receive: object, _send: object) -> None:
        await asyncio.sleep(30)

    webui.handlers["/mobile/hang"] = hang  # type: ignore[assignment]
    async with linked(fake_relay.base_url, webui.port) as link:
        socket = await fake_relay.connection()
        await link.reached(LinkState.CONNECTED)
        await fake_relay.send(relay_open(1, "/mobile/hang"))
        await fake_relay.send(relay_open(1, "/mobile/hang"))
        await fake_relay.closed()

    assert socket.close_code == 1002


def test_the_delay_doubles_to_a_ceiling_and_starts_over_after_a_healthy_connection() -> None:
    backoff = Backoff(initial=1.0, maximum=8.0, stable_after=30.0, jitter=0.0)
    delay = backoff.initial
    seen = []
    for _ in range(5):
        delay = backoff.after(delay, lived=0.5)
        seen.append(delay)
    assert seen == [2.0, 4.0, 8.0, 8.0, 8.0]
    assert backoff.after(8.0, lived=30.0) == 1.0


def test_the_delay_is_spread_within_the_jitter_band() -> None:
    backoff = Backoff(initial=1.0, maximum=60.0, stable_after=30.0, jitter=0.2)
    spread = [backoff.spread(10.0) for _ in range(200)]
    assert all(8.0 <= value <= 12.0 for value in spread)
    assert len({round(value, 3) for value in spread}) > 50


def test_the_default_policy_is_patient_but_bounded() -> None:
    assert FAST_BACKOFF.maximum < Backoff().maximum
    assert (Backoff().initial, Backoff().maximum) == (1.0, 60.0)
