"""[INPUT]
- app.remote_access.e2ee (POS: the daemon side of the remote-access E2EE protocol)

[OUTPUT]
- E2EEBrowser: the browser side of one E2EE session (Noise initiator plus the two frame directions)

[POS]
Test-only client. It speaks the protocol the way ``myrm-agent-frontend/src/lib/e2ee`` does, so server tests drive the
middleware and the routes with real handshakes and real ciphertext instead of mocks. The browser implementation
itself is checked against the same shared vectors (``shared/config/e2ee_noise_vectors.json``).
"""

from __future__ import annotations

import json

from app.remote_access.e2ee import (
    E2EE_CONTENT_TYPE,
    E2EE_PAIR_CIPHERTEXT_HEADER,
    E2EE_SESSION_HEADER,
    FrameContext,
    FrameKind,
    b64url_decode,
    b64url_encode,
    generate_keypair,
    get_e2ee_session_store,
)
from app.remote_access.e2ee.frames import FrameReceiver, FrameSender
from app.remote_access.e2ee.noise import Handshake, Role
from app.remote_access.e2ee.session import E2EE_PROLOGUE, E2EESessionStore

_EVENT_PREFIX = "event: e2ee_frame\ndata: "


class E2EEBrowser:
    """One browser tab's end of an E2EE session."""

    def __init__(self, session_id: str, sender: FrameSender, receiver: FrameReceiver) -> None:
        self.session_id = session_id
        self._sender = sender
        self._receiver = receiver

    @staticmethod
    def begin(server_public_key: bytes) -> tuple[Handshake, bytes]:
        """The first handshake message for a daemon whose static public key the browser already knows."""
        handshake = Handshake(Role.INITIATOR, prologue=E2EE_PROLOGUE, remote_static=server_public_key)
        return handshake, handshake.write_message()

    @classmethod
    def finish(cls, handshake: Handshake, reply: bytes) -> E2EEBrowser:
        """Complete the handshake with the daemon's reply; the session id is its encrypted payload."""
        session_id = handshake.read_message(reply).decode("ascii")
        keys = handshake.split()
        return cls(session_id, FrameSender(keys.initiator_to_responder), FrameReceiver(keys.responder_to_initiator))

    @classmethod
    async def connect(cls, store: E2EESessionStore | None = None) -> E2EEBrowser:
        """A session with a daemon of its own, without HTTP: the store is the global one unless another is given."""
        server_public_key, server_secret_key = generate_keypair()
        handshake, hello = cls.begin(server_public_key)
        _, reply = await (store or get_e2ee_session_store()).create_from_hello(hello=hello, static_secret=server_secret_key)
        return cls.finish(handshake, reply)

    def seal(self, kind: FrameKind, method: str, path: str, plaintext: bytes) -> str:
        context = FrameContext(method=method, path=path)
        return b64url_encode(self._sender.seal(plaintext, context.associated_data(kind)))

    def body(self, method: str, path: str, payload: object) -> bytes:
        """The request body ``{"v":2,"c":"<frame>"}`` carrying ``payload`` as JSON."""
        return self.envelope(self.seal(FrameKind.BODY, method, path, json.dumps(payload).encode("utf-8")))

    @staticmethod
    def envelope(frame: str) -> bytes:
        return json.dumps({"v": 2, "c": frame}).encode("ascii")

    def pair_header(self, method: str, path: str, token: str) -> str:
        return self.seal(FrameKind.PAIR, method, path, token.encode("utf-8"))

    def headers(self, content_type: str = E2EE_CONTENT_TYPE) -> list[tuple[str, str]]:
        return [("content-type", content_type), (E2EE_SESSION_HEADER, self.session_id)]

    def request_parts(
        self, method: str, path: str, token: str | None = None, payload: object | None = None
    ) -> tuple[list[tuple[str, str]], bytes | None]:
        """The headers and body of a sealed request; ``token``, if any, rides in the sealed pair header."""
        headers = self.headers()
        if token is not None:
            headers.append((E2EE_PAIR_CIPHERTEXT_HEADER, self.pair_header(method, path, token)))
        content = self.body(method, path, payload) if payload is not None else None
        return headers, content

    def open(self, kind: FrameKind, method: str, path: str, frame: str) -> bytes:
        context = FrameContext(method=method, path=path)
        return self._receiver.open(b64url_decode(frame), context.associated_data(kind))

    def open_json(self, method: str, path: str, response_body: bytes) -> object:
        """The JSON a sealed response body carries."""
        frame = json.loads(response_body)["c"]
        return json.loads(self.open(FrameKind.JSON, method, path, frame))

    def open_events(self, method: str, path: str, response_body: bytes) -> list[str]:
        """The plaintext events of a sealed event stream, in order."""
        events: list[str] = []
        for raw in response_body.decode("utf-8").split("\n\n"):
            if not raw:
                continue
            assert raw.startswith(_EVENT_PREFIX), raw
            frame = json.loads(raw.removeprefix(_EVENT_PREFIX))["c"]
            events.append(self.open(FrameKind.EVENT, method, path, frame).decode("utf-8"))
        return events
