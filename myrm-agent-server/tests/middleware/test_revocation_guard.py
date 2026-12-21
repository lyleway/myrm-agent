"""The revocation guard at the ASGI level: which connections it registers, how it closes them, and how it behaves around races.

Every message the server is asked to write is recorded, and a write can be held back like a peer that stopped reading, so the order
of open, revoke and close is set up exactly. The same behaviour over a real socket and the real middleware chain is in
``tests/remote_access/test_credential_revocation_live.py``.
"""

from __future__ import annotations

import asyncio
import itertools
import random
from collections.abc import Callable, Mapping
from typing import Literal

import pytest
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from app.core.security.auth.connection_registry import ConnectionRegistry, CredentialClass
from app.middleware.revocation_guard import RevocationGuardMiddleware, credential_class_of

BROWSER, PAIR, OPEN_NETWORK = CredentialClass.BROWSER, CredentialClass.PAIR, CredentialClass.OPEN_NETWORK

# Each test takes milliseconds; one that waits for a close that never goes out is reported after 30 s, not after the 300 s default.
pytestmark = pytest.mark.timeout(30)

Kind = Literal["websocket", "stream"]
KINDS: tuple[Kind, ...] = ("websocket", "stream")

# What the auth middlewares leave in ``scope["state"]`` for a request that was admitted on each class of credential.
IDENTITIES: dict[CredentialClass, dict[str, str]] = {
    BROWSER: {"auth_source": "webui_session", "admission_path": "public_ingress"},
    PAIR: {"auth_source": "pair_token", "admission_path": "public_ingress"},
    OPEN_NETWORK: {"auth_source": "loopback", "admission_path": "lan_direct"},
}
EVENT_STREAM = b"text/event-stream; charset=utf-8"

# 4401 is the code a client sees for a revoked credential (the application range, 401 in spirit): it is part of the contract.
CLOSE_OF: dict[Kind, Message] = {
    "websocket": {"type": "websocket.close", "code": 4401, "reason": "Credential revoked"},
    "stream": {"type": "http.response.body", "body": b"", "more_body": False},
}


async def _no_receive() -> Message:
    raise AssertionError("the guard must leave receive to the server")


class _Wire:
    """The server side of one connection: records every message it is asked to write; ``stall`` holds writes back like a peer that stopped reading."""

    def __init__(self, delay: Callable[[], float] | None = None) -> None:
        self.sent: list[Message] = []
        self._gate: asyncio.Event | None = None
        self._peer_gone = False
        self._delay = delay

    def stall(self) -> None:
        self._gate = asyncio.Event()

    def resume(self) -> None:
        assert self._gate is not None
        self._gate.set()

    def disconnect(self) -> None:
        """The peer goes away while writes are held back: each of them fails the way a server's ``send`` does."""
        self._peer_gone = True
        self.resume()

    @property
    def types(self) -> list[str]:
        return [message["type"] for message in self.sent]

    async def send(self, message: Message) -> None:
        if self._delay is not None:
            await asyncio.sleep(self._delay())
        if self._gate is not None:
            await self._gate.wait()
        if self._peer_gone:
            raise OSError("peer is gone")
        self.sent.append(message)


class _Handler:
    """A handler that opens its connection, waits to be told to write, and records how that write ended."""

    def __init__(
        self,
        kind: Kind,
        *,
        content_type: bytes | None = EVENT_STREAM,
        before_open: asyncio.Event | None = None,
        raises: Exception | None = None,
        order: itertools.count[int] | None = None,
    ) -> None:
        self.kind = kind
        self._content_type = content_type
        self._before_open = before_open
        self._raises = raises
        self._order = order
        self.entered = asyncio.Event()
        self.entered_order = -1
        self.opened = asyncio.Event()
        self.write_now = asyncio.Event()
        self.write_done = asyncio.Event()
        self.write_error: BaseException | None = None
        self.open_error: BaseException | None = None
        self.receive_given: Receive | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.receive_given = receive
        if self._order is not None:
            self.entered_order = next(self._order)
        self.entered.set()
        if self._before_open is not None:
            await self._before_open.wait()
        try:
            await send(self._opening())
        except OSError as exc:
            self.open_error = exc
            raise
        self.opened.set()
        await self.write_now.wait()
        try:
            if self._raises is not None:
                raise self._raises
            await send(self._chunk())
        except OSError as exc:
            self.write_error = exc
            raise (WebSocketDisconnect(1006) if self.kind == "websocket" else ClientDisconnect()) from exc
        finally:
            self.write_done.set()

    def _opening(self) -> Message:
        if self.kind == "websocket":
            return {"type": "websocket.accept"}
        headers = [(b"cache-control", b"no-store")]
        if self._content_type is not None:
            headers.append((b"content-type", self._content_type))
        return {"type": "http.response.start", "status": 200, "headers": headers}

    def _chunk(self) -> Message:
        if self.kind == "websocket":
            return {"type": "websocket.send", "text": "tick"}
        return {"type": "http.response.body", "body": b"data: tick\n\n", "more_body": True}


def _start(
    registry: ConnectionRegistry, handler: ASGIApp, wire: _Wire, identity: Mapping[str, str] | None, kind: Kind
) -> asyncio.Task[None]:
    scope: Scope = {
        "type": "websocket" if kind == "websocket" else "http",
        "path": "/probe",
        "headers": [],
        "state": dict(identity or {}),
    }
    return asyncio.create_task(RevocationGuardMiddleware(handler, registry)(scope, _no_receive, wire.send))


async def _within(event: asyncio.Event, seconds: float = 2.0) -> None:
    await asyncio.wait_for(event.wait(), seconds)


async def _until(condition: Callable[[], bool], seconds: float = 2.0) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.001)


async def _opened_or_ended(handler: _Handler, task: asyncio.Task[None]) -> None:
    """Wait until the handler's opening message went out, or the connection ended without one (refused, or revoked while opening)."""
    await _until(lambda: handler.opened.is_set() or task.done())


@pytest.fixture
def registry() -> ConnectionRegistry:
    return ConnectionRegistry()


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        pytest.param({"auth_source": "webui_session", "admission_path": "public_ingress"}, BROWSER, id="session"),
        pytest.param(
            {"auth_source": "webui_session", "admission_path": "loopback_direct"}, BROWSER, id="session-on-this-machine"
        ),
        pytest.param({"auth_source": "pair_token", "admission_path": "relay"}, PAIR, id="pair-token"),
        pytest.param({"auth_source": "loopback", "admission_path": "lan_direct"}, OPEN_NETWORK, id="open-lan"),
        pytest.param({"auth_source": "tailscale", "admission_path": "tailscale_direct"}, OPEN_NETWORK, id="open-tailnet"),
        pytest.param({"auth_source": "loopback", "admission_path": "loopback_direct"}, None, id="this-machine-is-not-revocable"),
        pytest.param(
            {"auth_source": "tailscale", "admission_path": "loopback_direct"}, None, id="tailscale-serve-proxy-on-this-machine"
        ),
        pytest.param({"auth_source": "e2ee_bootstrap", "admission_path": "relay"}, None, id="handshake"),
        pytest.param({"auth_source": "sandbox_api_key", "admission_path": "sandbox_cp"}, None, id="sandbox-api-key"),
        pytest.param({"auth_source": "cp_proxy", "admission_path": "sandbox_cp"}, None, id="control-plane"),
        pytest.param({"auth_source": None}, None, id="no-source"),
        pytest.param({}, None, id="no-identity"),
    ],
)
def test_the_class_of_a_request_comes_from_the_credential_that_admitted_it(
    state: dict[str, str | None], expected: CredentialClass | None
) -> None:
    assert credential_class_of(state) is expected


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("credential_class", list(CredentialClass))
async def test_a_connection_is_closed_when_its_class_is_revoked_and_its_handler_ends(
    registry: ConnectionRegistry, kind: Kind, credential_class: CredentialClass
) -> None:
    handler, wire = _Handler(kind), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[credential_class], kind)
    await _within(handler.opened)
    assert registry.live_count() == 1

    assert await registry.revoke([credential_class]) == 1

    assert wire.sent[-1] == CLOSE_OF[kind]
    handler.write_now.set()
    await guarded  # the handler fails because its connection was closed under it; the guard does not let that out
    assert isinstance(handler.write_error, OSError)
    assert wire.sent[-1] == CLOSE_OF[kind], "nothing may be written behind the close"
    assert registry.live_count() == 0


@pytest.mark.parametrize("kind", KINDS)
async def test_revoking_one_class_leaves_the_connections_of_the_other_classes_open(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    opened = {credential_class: (_Handler(kind), _Wire()) for credential_class in CredentialClass}
    tasks = [
        _start(registry, handler, wire, IDENTITIES[credential_class], kind)
        for credential_class, (handler, wire) in opened.items()
    ]
    for handler, _ in opened.values():
        await _within(handler.opened)

    assert await registry.revoke([BROWSER]) == 1

    assert opened[BROWSER][1].sent[-1] == CLOSE_OF[kind]
    assert registry.live_count() == 2
    for handler, _ in opened.values():
        handler.write_now.set()
    await asyncio.gather(*tasks)
    assert opened[BROWSER][0].write_error is not None
    for survivor in (PAIR, OPEN_NETWORK):
        handler, wire = opened[survivor]
        assert handler.write_error is None
        assert CLOSE_OF[kind] not in wire.sent


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "identity",
    [
        pytest.param({"auth_source": "loopback", "admission_path": "loopback_direct"}, id="this-machine"),
        pytest.param({"auth_source": "e2ee_bootstrap", "admission_path": "relay"}, id="handshake"),
        pytest.param({"auth_source": "sandbox_api_key", "admission_path": "sandbox_cp"}, id="sandbox"),
        pytest.param({}, id="unauthenticated"),
    ],
)
async def test_connections_that_no_revocation_reaches_are_never_registered_or_closed(
    registry: ConnectionRegistry, kind: Kind, identity: dict[str, str]
) -> None:
    handler, wire = _Handler(kind), _Wire()
    guarded = _start(registry, handler, wire, identity, kind)
    await _within(handler.opened)

    assert registry.live_count() == 0
    assert await registry.revoke(list(CredentialClass)) == 0

    handler.write_now.set()
    await guarded
    assert handler.write_error is None
    assert wire.types == _opening_and_chunk_types(kind)


def _opening_and_chunk_types(kind: Kind) -> list[str]:
    return ["websocket.accept", "websocket.send"] if kind == "websocket" else ["http.response.start", "http.response.body"]


@pytest.mark.parametrize(
    ("content_type", "registered"),
    [
        pytest.param(b"text/event-stream", True, id="plain"),
        pytest.param(b"text/event-stream; charset=utf-8", True, id="with-charset"),
        pytest.param(b"TEXT/Event-Stream;charset=utf-8", True, id="any-case-no-space"),
        pytest.param(b"text/event-streams", False, id="longer-subtype"),
        pytest.param(b"application/json", False, id="json"),
        pytest.param(b"text/plain", False, id="text"),
        pytest.param(None, False, id="no-content-type"),
    ],
)
async def test_only_event_streams_are_registered_among_http_responses(
    registry: ConnectionRegistry, content_type: bytes | None, registered: bool
) -> None:
    handler, wire = _Handler("stream", content_type=content_type), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], "stream")
    await _within(handler.opened)

    assert (registry.live_count() == 1) is registered
    assert await registry.revoke([BROWSER]) == int(registered)

    handler.write_now.set()
    await guarded
    assert (handler.write_error is not None) is registered


@pytest.mark.parametrize("kind", KINDS)
async def test_a_handshake_that_was_admitted_before_a_revocation_and_accepted_after_it_is_refused(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    """The guard takes its snapshot on entry, before authentication: a revocation between entry and the opening message must catch it."""
    gate = asyncio.Event()
    handler, wire = _Handler(kind, before_open=gate), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], kind)
    await _within(handler.entered)

    assert await registry.revoke([BROWSER]) == 0
    gate.set()
    handler.write_now.set()
    await guarded

    if kind == "websocket":
        assert wire.sent == [CLOSE_OF["websocket"]], "the handshake is refused: no accept is ever written"
        assert isinstance(handler.open_error, OSError)
    else:
        assert wire.sent[-1] == CLOSE_OF["stream"]
        assert [message["type"] for message in wire.sent] == ["http.response.start", "http.response.body"]
    assert registry.live_count() == 0


@pytest.mark.parametrize("kind", KINDS)
async def test_a_revocation_that_lands_while_the_opening_message_is_in_flight_closes_the_connection(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    handler, wire = _Handler(kind), _Wire()
    wire.stall()
    guarded = _start(registry, handler, wire, IDENTITIES[PAIR], kind)
    await _within(handler.entered)
    await asyncio.sleep(0)  # the opening message is now held back inside the guard's send

    assert await registry.revoke([PAIR]) == 0, "nothing is registered yet, so there is nothing for revoke to close"
    wire.resume()
    await _within(handler.opened)

    assert wire.sent == [_opening_of(kind), CLOSE_OF[kind]]
    assert registry.live_count() == 0
    handler.write_now.set()
    await guarded
    assert isinstance(handler.write_error, OSError)


def _opening_of(kind: Kind) -> Message:
    if kind == "websocket":
        return {"type": "websocket.accept"}
    return {
        "type": "http.response.start",
        "status": 200,
        "headers": [(b"cache-control", b"no-store"), (b"content-type", EVENT_STREAM)],
    }


@pytest.mark.parametrize("kind", KINDS)
async def test_a_connection_that_opens_after_a_revocation_is_a_new_connection_and_stays_open(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    await registry.revoke([BROWSER])
    handler, wire = _Handler(kind), _Wire()

    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], kind)
    await _within(handler.opened)
    handler.write_now.set()
    await guarded

    assert handler.write_error is None
    assert CLOSE_OF[kind] not in wire.sent


@pytest.mark.parametrize("kind", KINDS)
async def test_a_write_that_races_the_close_gets_the_error_instead_of_landing_behind_it(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    """The connection is marked before its close is written; a peer that stopped reading holds the close back, never the error."""
    handler, wire = _Handler(kind), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], kind)
    await _within(handler.opened)
    wire.stall()

    revoking = asyncio.create_task(registry.revoke([BROWSER]))
    await asyncio.sleep(0.01)
    assert registry.live_count() == 0 and not revoking.done()
    handler.write_now.set()
    await _within(handler.write_done)

    assert isinstance(handler.write_error, OSError)
    assert len(wire.sent) == 1, "only the opening message was written; neither the late write nor the close got through yet"
    wire.resume()
    assert await revoking == 1
    assert wire.sent[-1] == CLOSE_OF[kind]
    await guarded


async def _end_handler_while_close_is_held_back(
    registry: ConnectionRegistry, kind: Kind
) -> tuple[asyncio.Task[None], asyncio.Task[int], _Wire]:
    """A revoked connection whose peer stopped reading: the handler has ended on the error, the close is still held back."""
    handler, wire = _Handler(kind), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], kind)
    await _within(handler.opened)
    wire.stall()
    revoking = asyncio.create_task(registry.revoke([BROWSER]))
    handler.write_now.set()
    await _within(handler.write_done)
    await asyncio.sleep(0.02)
    return guarded, revoking, wire


@pytest.mark.parametrize("kind", KINDS)
async def test_the_call_of_a_revoked_connection_returns_only_after_its_close_went_out(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    """A server closes the transport once the application returns; a close still waiting for a stalled peer would then never be written."""
    guarded, revoking, wire = await _end_handler_while_close_is_held_back(registry, kind)

    assert not guarded.done()
    wire.resume()
    await guarded

    assert wire.sent[-1] == CLOSE_OF[kind]
    assert await revoking == 1


@pytest.mark.parametrize("kind", KINDS)
async def test_the_call_of_a_revoked_connection_also_returns_when_its_peer_is_gone_before_the_close_went_out(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    guarded, revoking, wire = await _end_handler_while_close_is_held_back(registry, kind)

    wire.disconnect()
    await asyncio.wait_for(guarded, 2.0)

    assert CLOSE_OF[kind] not in wire.sent
    assert await revoking == 1


@pytest.mark.parametrize("kind", KINDS)
async def test_errors_of_connections_that_were_not_revoked_still_propagate_and_unregister(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    handler, wire = _Handler(kind, raises=RuntimeError("handler bug")), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], kind)
    await _within(handler.opened)
    assert registry.live_count() == 1

    handler.write_now.set()
    with pytest.raises(RuntimeError, match="handler bug"):
        await guarded

    assert registry.live_count() == 0


@pytest.mark.parametrize("kind", KINDS)
async def test_any_error_of_a_revoked_connection_is_swallowed_but_cancellation_is_not(
    registry: ConnectionRegistry, kind: Kind
) -> None:
    failing, failing_wire = _Handler(kind, raises=ValueError("failed while closing")), _Wire()
    cancelled, cancelled_wire = _Handler(kind), _Wire()
    failing_task = _start(registry, failing, failing_wire, IDENTITIES[PAIR], kind)
    cancelled_task = _start(registry, cancelled, cancelled_wire, IDENTITIES[PAIR], kind)
    await _within(failing.opened)
    await _within(cancelled.opened)
    await registry.revoke([PAIR])

    failing.write_now.set()
    await failing_task
    cancelled_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled_task
    assert registry.live_count() == 0


@pytest.mark.parametrize("kind", KINDS)
async def test_a_connection_that_ends_by_itself_leaves_the_registry(registry: ConnectionRegistry, kind: Kind) -> None:
    handler, wire = _Handler(kind), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[OPEN_NETWORK], kind)
    await _within(handler.opened)
    assert registry.live_count() == 1

    handler.write_now.set()
    await guarded

    assert registry.live_count() == 0
    assert await registry.revoke([OPEN_NETWORK]) == 0


async def test_receive_reaches_the_application_untouched(registry: ConnectionRegistry) -> None:
    handler, wire = _Handler("websocket"), _Wire()
    guarded = _start(registry, handler, wire, IDENTITIES[BROWSER], "websocket")
    await _within(handler.opened)

    assert handler.receive_given is _no_receive

    guarded.cancel()
    await asyncio.gather(guarded, return_exceptions=True)


async def test_scopes_that_are_neither_http_nor_websocket_pass_through_unchanged(registry: ConnectionRegistry) -> None:
    seen: dict[str, object] = {}

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.update(scope=scope, receive=receive, send=send)

    scope: Scope = {"type": "lifespan"}
    wire = _Wire()
    await RevocationGuardMiddleware(app, registry)(scope, _no_receive, wire.send)

    assert seen == {"scope": scope, "receive": _no_receive, "send": wire.send}
    assert "state" not in scope


async def test_a_layer_that_copies_the_scope_still_shares_the_state_the_auth_layers_write(registry: ConnectionRegistry) -> None:
    """Text sanitising and body replacement copy the scope; the guard creates ``state`` first so the copy and the original share it."""
    handler, wire = _Handler("stream"), _Wire()

    async def copying_layer_with_auth(scope: Scope, receive: Receive, send: Send) -> None:
        copied = {**scope}
        copied["state"].update(IDENTITIES[BROWSER])
        await handler(copied, receive, send)

    scope: Scope = {"type": "http", "path": "/probe", "headers": []}
    guarded = asyncio.create_task(RevocationGuardMiddleware(copying_layer_with_auth, registry)(scope, _no_receive, wire.send))
    await _within(handler.opened)

    assert registry.live_count() == 1
    assert await registry.revoke([BROWSER]) == 1
    handler.write_now.set()
    await guarded


@pytest.mark.parametrize("seed", [1, 2, 3])
async def test_no_connection_that_entered_before_a_revocation_survives_it_and_none_that_entered_after_is_closed(
    registry: ConnectionRegistry, seed: int
) -> None:
    """Connections arrive at random moments around a revocation of one class, each with randomly slow first writes: the connections
    that entered before it are all closed, those that entered after it are all left alone, and the class that was not revoked is untouched."""
    rng = random.Random(seed)
    order = itertools.count()
    entries: list[tuple[CredentialClass, Kind, _Handler, _Wire, asyncio.Task[None]]] = []

    async def arrive(delay: float, credential_class: CredentialClass, kind: Kind) -> None:
        await asyncio.sleep(delay)
        handler, wire = _Handler(kind, order=order), _Wire(delay=lambda: rng.random() * 0.004)
        entries.append(
            (credential_class, kind, handler, wire, _start(registry, handler, wire, IDENTITIES[credential_class], kind))
        )

    arrivals = [
        asyncio.create_task(arrive(rng.random() * 0.02, rng.choice([BROWSER, PAIR]), rng.choice(KINDS))) for _ in range(120)
    ]
    await asyncio.sleep(0.01)
    revoked_at = next(order)
    await registry.revoke([BROWSER])
    await asyncio.gather(*arrivals)
    for _, _, handler, _, task in entries:
        await _opened_or_ended(handler, task)
        handler.write_now.set()
    await asyncio.gather(*(task for *_, task in entries))

    assert len(entries) == 120
    before = [entry for entry in entries if entry[0] is BROWSER and entry[2].entered_order < revoked_at]
    after = [entry for entry in entries if entry[0] is BROWSER and entry[2].entered_order > revoked_at]
    assert before and after, "the revocation must fall inside the arrivals for the test to mean anything"
    for _, kind, handler, wire, _ in before:
        assert wire.sent[-1] == CLOSE_OF[kind]
        assert isinstance(handler.write_error, OSError) or isinstance(handler.open_error, OSError)
    for _, kind, handler, wire, _ in [*after, *(entry for entry in entries if entry[0] is PAIR)]:
        assert handler.write_error is None
        assert CLOSE_OF[kind] not in wire.sent
    assert registry.live_count() == 0
