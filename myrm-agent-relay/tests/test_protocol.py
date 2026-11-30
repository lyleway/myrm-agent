"""The wire format: shared vectors, malformed input, and credit windows."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from myrm_agent_relay import protocol
from myrm_agent_relay.protocol import (
    Frame,
    Kind,
    OpenRequest,
    ProtocolError,
    Reset,
    ResponseHead,
    StreamClosedError,
    Window,
    decode,
    encode,
    encode_credit,
    encode_head,
    encode_open,
    encode_reset,
    parse_credit,
    parse_head,
    parse_open,
    parse_reset,
)

_VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "shared" / "config" / "relay_wire_vectors.json").read_text("utf-8")
)


def _payload(entry: dict[str, object]) -> bytes:
    kind = Kind[str(entry["kind"])]
    fields = entry.get("json")
    if kind is Kind.OPEN:
        assert isinstance(fields, dict)
        return encode_open(
            OpenRequest(fields["method"], fields["target"], [tuple(pair) for pair in fields["headers"]], fields["peer"])
        )
    if kind is Kind.HEAD:
        assert isinstance(fields, dict)
        return encode_head(ResponseHead(fields["status"], [tuple(pair) for pair in fields["headers"]]))
    if kind is Kind.RESET:
        assert isinstance(fields, dict)
        return encode_reset(Reset(fields["code"], fields["message"]))
    if kind is Kind.CREDIT:
        return encode_credit(int(str(entry["amount"])))
    return bytes.fromhex(str(entry["hex"]))[5:]


@pytest.mark.parametrize("entry", _VECTORS["frames"], ids=lambda entry: entry["name"])
def test_vector_frames_round_trip(entry: dict[str, object]) -> None:
    raw = bytes.fromhex(str(entry["hex"]))
    frame = decode(raw)
    assert frame.kind is Kind[str(entry["kind"])]
    assert frame.stream == entry["stream"]
    assert encode(Frame(frame.kind, frame.stream, _payload(entry))) == raw


def test_vector_constants_match_the_implementation() -> None:
    constants = _VECTORS["constants"]
    assert constants == {
        "max_chunk": protocol.MAX_CHUNK,
        "window": protocol.WINDOW,
        "max_control_bytes": protocol.MAX_CONTROL_BYTES,
    }
    assert _VECTORS["subprotocol"] == protocol.SUBPROTOCOL


@pytest.mark.parametrize("entry", _VECTORS["malformed"], ids=lambda entry: entry["name"])
def test_vector_malformed_frames_are_refused(entry: dict[str, object]) -> None:
    parsers = {"open": parse_open, "head": parse_head, "reset": parse_reset, "credit": parse_credit}
    with pytest.raises(ProtocolError):
        frame = decode(bytes.fromhex(str(entry["hex"])))
        parsers[str(entry["parse"])](frame.payload)


def test_decoded_json_payloads_carry_what_was_encoded() -> None:
    request = OpenRequest("POST", "/a?b=c", [("x", "1"), ("x", "2")], "198.51.100.2")
    assert parse_open(encode_open(request)) == request
    assert parse_head(encode_head(ResponseHead(204, []))) == ResponseHead(204, [])
    assert parse_reset(encode_reset(Reset("busy", "later"))) == Reset("busy", "later")
    assert parse_credit(encode_credit(7)) == 7


async def test_window_waits_for_credit_and_wakes_on_give() -> None:
    window = Window(10)
    assert await window.take(4) == 4
    assert await window.take(100) == 6
    waiter = asyncio.create_task(window.take(5))
    await asyncio.sleep(0)
    assert not waiter.done()
    window.give(3)
    assert await asyncio.wait_for(waiter, 1) == 3


async def test_closing_a_window_releases_its_waiters_with_an_error() -> None:
    window = Window(0)
    waiter = asyncio.create_task(window.take(1))
    await asyncio.sleep(0)
    window.close()
    with pytest.raises(StreamClosedError):
        await asyncio.wait_for(waiter, 1)
    with pytest.raises(StreamClosedError):
        await window.take(1)


async def test_credit_is_capped_so_a_peer_cannot_overflow_the_counter() -> None:
    window = Window(0)
    window.give(2**40)
    assert await window.take(2**40) == 2**31 - 1
