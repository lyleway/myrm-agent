"""In-memory E2EE session registry: one Noise session per browser tab that paired.

[INPUT]
- The first handshake message of a browser (``-> e, es``) and the daemon's static secret key

[OUTPUT]
- ``E2EESession``: the two frame directions of one session, sealed and opened per request
- ``E2EESessionStore``: creates a session from a hello and looks it up by id (TTL 1 h sliding, 256 at most)
- the header, content type and version constants the middleware and the router share

[POS]
Session registry. Maps a session id to the crypto state of the handshake that created it; nothing here is persisted,
so a daemon restart ends every session and the browser handshakes again.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass

from app.remote_access.e2ee.crypto import E2EECryptoError, b64url_decode, b64url_encode, new_session_id
from app.remote_access.e2ee.frames import FRAME_VERSION, FrameContext, FrameKind, FrameReceiver, FrameSender
from app.remote_access.e2ee.noise import PROTOCOL_NAME, Handshake, Role

E2EE_PROTOCOL_VERSION = FRAME_VERSION
E2EE_ALGORITHM = PROTOCOL_NAME.decode("ascii")
E2EE_SESSION_TTL_SECONDS = 60 * 60
E2EE_MAX_SESSIONS = 256
E2EE_SESSION_HEADER = "X-E2EE-Session"
E2EE_PAIR_CIPHERTEXT_HEADER = "X-E2EE-Pair-Token"
E2EE_CONTENT_TYPE = "application/e2ee+json"
# Bound into the handshake hash: a handshake of another protocol version or purpose cannot authenticate.
E2EE_PROLOGUE = b"myrm-remote-e2ee/%d" % E2EE_PROTOCOL_VERSION


@dataclass(slots=True)
class E2EESession:
    session_id: str
    sender: FrameSender  # the daemon's frames to the browser
    receiver: FrameReceiver  # the browser's frames to the daemon
    expires_at: float

    def seal(self, plaintext: bytes, context: FrameContext, kind: FrameKind) -> str:
        """The wire text of a frame carrying ``plaintext`` for the request ``context`` describes."""
        return b64url_encode(self.sender.seal(plaintext, context.associated_data(kind)))

    def open(self, wire: str, context: FrameContext, kind: FrameKind) -> bytes:
        return self.receiver.open(b64url_decode(wire), context.associated_data(kind))

    def seal_envelope(self, plaintext: bytes, context: FrameContext, kind: FrameKind) -> bytes:
        """``{"v":2,"c":"<frame>"}``: the JSON a sealed body or a sealed event travels as."""
        return json.dumps({"v": E2EE_PROTOCOL_VERSION, "c": self.seal(plaintext, context, kind)}, separators=(",", ":")).encode(
            "ascii"
        )


def parse_envelope(raw: bytes) -> str:
    """The frame text of a request body ``{"v":2,"c":"<frame>"}``."""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise E2EECryptoError("Invalid encrypted JSON body") from exc
    if not isinstance(payload, dict) or payload.get("v") != E2EE_PROTOCOL_VERSION:
        raise E2EECryptoError("Unsupported encrypted body version")
    frame = payload.get("c")
    if not isinstance(frame, str) or not frame:
        raise E2EECryptoError("Missing encrypted payload")
    return frame


class E2EESessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, E2EESession] = {}
        self._lock = asyncio.Lock()

    async def create_from_hello(
        self,
        *,
        hello: bytes,
        static_secret: bytes,
        ttl_seconds: int = E2EE_SESSION_TTL_SECONDS,
    ) -> tuple[E2EESession, bytes]:
        """Answer a browser's first handshake message: the new session and the reply message to send back.

        The session id travels inside the reply's encrypted payload, so a handshake that was tampered with on the
        way cannot hand the browser another id.
        """
        session_id = new_session_id()
        handshake = Handshake(Role.RESPONDER, prologue=E2EE_PROLOGUE, static_secret=static_secret)
        handshake.read_message(hello)
        reply = handshake.write_message(session_id.encode("ascii"))
        keys = handshake.split()
        session = E2EESession(
            session_id=session_id,
            sender=FrameSender(keys.responder_to_initiator),
            receiver=FrameReceiver(keys.initiator_to_responder),
            expires_at=time.time() + ttl_seconds,
        )
        async with self._lock:
            self._prune_locked()
            if len(self._sessions) >= E2EE_MAX_SESSIONS:
                oldest_id = min(self._sessions, key=lambda sid: self._sessions[sid].expires_at)
                self._sessions.pop(oldest_id, None)
            self._sessions[session_id] = session
        return session, reply

    async def get(self, session_id: str | None) -> E2EESession | None:
        if not session_id:
            return None
        async with self._lock:
            self._prune_locked()
            return self._sessions.get(session_id)

    async def refresh(self, session_id: str) -> None:
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.expires_at = time.time() + E2EE_SESSION_TTL_SECONDS

    def _prune_locked(self) -> None:
        now = time.time()
        expired = [sid for sid, session in self._sessions.items() if session.expires_at <= now]
        for sid in expired:
            self._sessions.pop(sid, None)


_store = E2EESessionStore()


def get_e2ee_session_store() -> E2EESessionStore:
    return _store


__all__ = [
    "E2EE_ALGORITHM",
    "E2EE_CONTENT_TYPE",
    "E2EE_MAX_SESSIONS",
    "E2EE_PAIR_CIPHERTEXT_HEADER",
    "E2EE_PROLOGUE",
    "E2EE_PROTOCOL_VERSION",
    "E2EE_SESSION_HEADER",
    "E2EE_SESSION_TTL_SECONDS",
    "E2EESession",
    "E2EESessionStore",
    "get_e2ee_session_store",
    "parse_envelope",
]
