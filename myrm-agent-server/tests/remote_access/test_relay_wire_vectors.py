"""The daemon half of the relay wire format against the vectors the relay package is tested with.

``shared/config/relay_wire_vectors.json`` holds bytes the relay and this connector must agree on. This side implements
the directions a daemon needs (decode every frame, parse OPEN, build HEAD, read and build RESET and CREDIT), so the
vectors that need the other direction are checked only by the relay's own suite.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.remote_access.relay import protocol
from app.remote_access.relay.protocol import (
    Frame,
    Kind,
    ProtocolError,
    Reset,
    ResponseHead,
    StreamClosedError,
    Window,
    decode,
    encode,
    encode_credit,
    encode_head,
    encode_reset,
    parse_credit,
    parse_open,
    parse_reset,
)

_VECTORS = json.loads((Path(__file__).resolve().parents[3] / "shared" / "config" / "relay_wire_vectors.json").read_text("utf-8"))
_FRAMES = _VECTORS["frames"]
_MALFORMED = [entry for entry in _VECTORS["malformed"] if entry.get("parse") != "head"]


def _pairs(raw: list[list[str]]) -> list[tuple[str, str]]:
    return [(name, value) for name, value in raw]


@pytest.mark.parametrize("entry", _FRAMES, ids=lambda entry: entry["name"])
def test_every_vector_frame_decodes_and_re_encodes_to_the_same_bytes(entry: dict[str, object]) -> None:
    raw = bytes.fromhex(str(entry["hex"]))
    frame = decode(raw)
    assert frame.kind is Kind[str(entry["kind"])]
    assert frame.stream == entry["stream"]
    assert encode(frame) == raw


def test_open_vectors_parse_to_the_request_they_describe() -> None:
    for entry in (entry for entry in _FRAMES if entry["kind"] == "OPEN"):
        fields = entry["json"]
        request = parse_open(decode(bytes.fromhex(str(entry["hex"]))).payload)
        assert (request.method, request.target, request.peer) == (fields["method"], fields["target"], fields["peer"])
        assert list(request.headers) == _pairs(fields["headers"])


def test_the_head_vector_is_what_this_side_builds() -> None:
    entry = next(entry for entry in _FRAMES if entry["kind"] == "HEAD")
    fields = entry["json"]
    built = encode_head(ResponseHead(fields["status"], _pairs(fields["headers"])))
    assert built == decode(bytes.fromhex(str(entry["hex"]))).payload


def test_the_reset_vector_is_read_and_built_identically() -> None:
    entry = next(entry for entry in _FRAMES if entry["kind"] == "RESET")
    fields = entry["json"]
    payload = decode(bytes.fromhex(str(entry["hex"]))).payload
    assert parse_reset(payload) == Reset(fields["code"], fields["message"])
    assert encode_reset(Reset(fields["code"], fields["message"])) == payload


def test_the_credit_vector_is_read_and_built_identically() -> None:
    entry = next(entry for entry in _FRAMES if entry["kind"] == "CREDIT")
    payload = decode(bytes.fromhex(str(entry["hex"]))).payload
    assert parse_credit(payload) == entry["amount"]
    assert encode_credit(int(str(entry["amount"]))) == payload


def test_data_and_end_vectors_carry_their_payload_untouched() -> None:
    for entry in (entry for entry in _FRAMES if entry["kind"] in {"DATA", "END"}):
        raw = bytes.fromhex(str(entry["hex"]))
        assert encode(Frame(Kind[str(entry["kind"])], int(str(entry["stream"])), raw[5:])) == raw


def test_the_constants_match_the_relay_and_the_vector_file() -> None:
    assert _VECTORS["constants"] == {
        "max_chunk": protocol.MAX_CHUNK,
        "window": protocol.WINDOW,
        "max_control_bytes": protocol.MAX_CONTROL_BYTES,
    }
    assert _VECTORS["subprotocol"] == protocol.SUBPROTOCOL


@pytest.mark.parametrize("entry", _MALFORMED, ids=lambda entry: entry["name"])
def test_malformed_vectors_are_refused(entry: dict[str, object]) -> None:
    parsers = {"open": parse_open, "reset": parse_reset, "credit": parse_credit}
    with pytest.raises(ProtocolError):
        frame = decode(bytes.fromhex(str(entry["hex"])))
        parsers[str(entry["parse"])](frame.payload)


async def test_credit_a_window_is_given_wakes_a_sender_waiting_for_it() -> None:
    window = Window(0)
    waiter = asyncio.create_task(window.take(10))
    await asyncio.sleep(0)
    assert not waiter.done()
    window.give(4)
    assert await asyncio.wait_for(waiter, 1) == 4


async def test_closing_a_window_releases_a_waiting_sender_with_an_error() -> None:
    window = Window(0)
    waiter = asyncio.create_task(window.take(1))
    await asyncio.sleep(0)
    window.close()
    with pytest.raises(StreamClosedError):
        await asyncio.wait_for(waiter, 1)
