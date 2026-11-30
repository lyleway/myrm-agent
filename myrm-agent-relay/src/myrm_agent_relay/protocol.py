"""Wire format between the relay and a daemon's connector.

[INPUT]
- (stdlib only)

[OUTPUT]
- Kind, Frame, encode, decode, ProtocolError: the binary frame and its codec
- OpenRequest, ResponseHead, Reset and their encode/parse pairs: the JSON payloads
- Window: credit that bounds the bytes in flight in one direction of one exchange

[POS]
One WebSocket carries many HTTP exchanges ("streams"). Every binary message is ``kind (u8) | stream (u32, big endian)
| payload``. The daemon dials out, so the relay is the one that opens an exchange: ``OPEN`` carries the request line
and headers, request ``DATA``/``END`` follow, the daemon answers ``HEAD``, response ``DATA`` and ``END``, and either
side may end the exchange with ``RESET``. ``CREDIT`` is the receiver's permission for the sender to put more ``DATA``
on the wire; without it a slow phone would make the relay buffer whatever a fast desktop produces.

The connector in ``myrm-agent-server/app/remote_access/relay`` implements the other end. Both are held to the same
bytes by ``shared/config/relay_wire_vectors.json``.
"""

from __future__ import annotations

import asyncio
import json
import struct
from dataclasses import dataclass
from enum import IntEnum, StrEnum

SUBPROTOCOL = "myrm-relay.v1"

# Largest DATA payload, and the unit exchanges are cut into so no exchange holds the shared socket for long.
MAX_CHUNK = 64 * 1024
# Bytes a sender may have in flight per exchange and direction before the receiver tops the credit up.
WINDOW = 256 * 1024
# OPEN/HEAD/RESET carry headers as JSON; the relay caps what it forwards well below this.
MAX_CONTROL_BYTES = 64 * 1024

_HEADER = struct.Struct(">BI")
_CREDIT = struct.Struct(">I")
MAX_MESSAGE_BYTES = max(MAX_CHUNK, MAX_CONTROL_BYTES) + _HEADER.size
_MAX_CREDIT = 2**31 - 1

Headers = list[tuple[str, str]]


class Kind(IntEnum):
    OPEN = 1
    DATA = 2
    END = 3
    HEAD = 4
    RESET = 5
    CREDIT = 6


class ResetCode(StrEnum):
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    FORBIDDEN = "forbidden"
    UPSTREAM = "upstream_failed"
    TOO_LARGE = "too_large"
    BUSY = "busy"
    PROTOCOL = "protocol"


class ProtocolError(ValueError):
    """A peer sent bytes that are not this protocol."""


class StreamClosedError(Exception):
    """The exchange ended while a sender was waiting for credit."""


@dataclass(frozen=True, slots=True)
class Frame:
    kind: Kind
    stream: int
    payload: bytes = b""


@dataclass(frozen=True, slots=True)
class OpenRequest:
    method: str
    target: str
    headers: Headers
    peer: str


@dataclass(frozen=True, slots=True)
class ResponseHead:
    status: int
    headers: Headers


@dataclass(frozen=True, slots=True)
class Reset:
    code: str
    message: str


def encode(frame: Frame) -> bytes:
    return _HEADER.pack(frame.kind, frame.stream) + frame.payload


def decode(raw: bytes) -> Frame:
    if len(raw) < _HEADER.size:
        raise ProtocolError("Frame is shorter than its header")
    kind, stream = _HEADER.unpack_from(raw)
    try:
        parsed = Kind(kind)
    except ValueError:
        raise ProtocolError(f"Unknown frame kind {kind}") from None
    return Frame(parsed, stream, raw[_HEADER.size :])


def _json(payload: dict[str, object]) -> bytes:
    # Sorted keys and ASCII escapes keep the bytes identical across implementations, which the shared vectors rely on.
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("ascii")


def _object(payload: bytes) -> dict[str, object]:
    try:
        parsed: object = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProtocolError("Control payload is not JSON") from None
    if not isinstance(parsed, dict):
        raise ProtocolError("Control payload is not an object")
    return {str(key): value for key, value in parsed.items()}


def _headers(value: object) -> Headers:
    if not isinstance(value, list):
        raise ProtocolError("Headers must be a list")
    pairs: Headers = []
    for item in value:
        if not (isinstance(item, list) and len(item) == 2 and all(isinstance(part, str) for part in item)):
            raise ProtocolError("Header must be a [name, value] pair")
        pairs.append((item[0], item[1]))
    return pairs


def _string(fields: dict[str, object], name: str) -> str:
    value = fields.get(name)
    if not isinstance(value, str):
        raise ProtocolError(f"Field '{name}' must be a string")
    return value


def encode_open(request: OpenRequest) -> bytes:
    headers: list[object] = [[name, value] for name, value in request.headers]
    return _json({"headers": headers, "method": request.method, "peer": request.peer, "target": request.target})


def parse_open(payload: bytes) -> OpenRequest:
    fields = _object(payload)
    return OpenRequest(
        method=_string(fields, "method"),
        target=_string(fields, "target"),
        headers=_headers(fields.get("headers")),
        peer=_string(fields, "peer"),
    )


def encode_head(head: ResponseHead) -> bytes:
    headers: list[object] = [[name, value] for name, value in head.headers]
    return _json({"headers": headers, "status": head.status})


def parse_head(payload: bytes) -> ResponseHead:
    fields = _object(payload)
    status = fields.get("status")
    if not isinstance(status, int) or isinstance(status, bool) or not 100 <= status <= 599:
        raise ProtocolError("Field 'status' must be an HTTP status code")
    return ResponseHead(status=status, headers=_headers(fields.get("headers")))


def encode_reset(reset: Reset) -> bytes:
    return _json({"code": reset.code, "message": reset.message})


def parse_reset(payload: bytes) -> Reset:
    fields = _object(payload)
    return Reset(code=_string(fields, "code"), message=_string(fields, "message"))


def encode_credit(amount: int) -> bytes:
    return _CREDIT.pack(amount)


def parse_credit(payload: bytes) -> int:
    if len(payload) != _CREDIT.size:
        raise ProtocolError("Credit must be one u32")
    return int(_CREDIT.unpack(payload)[0])


class Window:
    """Credit one side holds for sending on one exchange; the peer tops it up as it consumes."""

    def __init__(self, size: int = WINDOW) -> None:
        self._available = size
        self._changed = asyncio.Event()
        self._closed = False

    async def take(self, wanted: int) -> int:
        """Wait until some credit exists, then take up to ``wanted`` bytes of it."""
        while self._available <= 0:
            if self._closed:
                raise StreamClosedError
            self._changed.clear()
            await self._changed.wait()
        if self._closed:
            raise StreamClosedError
        taken = min(wanted, self._available)
        self._available -= taken
        return taken

    def give(self, amount: int) -> None:
        self._available = min(self._available + amount, _MAX_CREDIT)
        self._changed.set()

    def close(self) -> None:
        self._closed = True
        self._changed.set()
