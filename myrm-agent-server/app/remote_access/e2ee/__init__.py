"""Remote-access E2EE subpackage.

[INPUT]
- app.remote_access.e2ee.crypto (POS: X25519 key pairs, base64, session ids)
- app.remote_access.e2ee.noise (POS: the Noise_NK handshake and AEAD)
- app.remote_access.e2ee.frames (POS: counter-numbered, context-bound transport frames with a replay window)
- app.remote_access.e2ee.handshake_limit (POS: per-source limit on handshakes)
- app.remote_access.e2ee.keystore (POS: daemon X25519 keypair persistence)
- app.remote_access.e2ee.session (POS: in-memory session registry)
- app.remote_access.e2ee.sealed_response (POS: ASGI send that seals the response of an E2EE request)

[OUTPUT]
- Handshake, frame, session, keystore and response-sealing helpers for mobile remote E2EE.

[POS]
Mobile remote E2EE 子包聚合出口。对外统一导出握手、帧、会话、keystore 与响应加密 API。
"""

from app.remote_access.e2ee.crypto import (
    E2EECryptoError,
    b64url_decode,
    b64url_encode,
    generate_keypair,
    public_key_b64,
    public_key_from_b64,
)
from app.remote_access.e2ee.frames import FrameContext, FrameKind
from app.remote_access.e2ee.handshake_limit import HANDSHAKES_PER_MINUTE, admit_handshake
from app.remote_access.e2ee.keystore import DaemonKeypair, load_or_create_daemon_keypair
from app.remote_access.e2ee.noise import HandshakeError
from app.remote_access.e2ee.sealed_response import SealedResponse
from app.remote_access.e2ee.session import (
    E2EE_CONTENT_TYPE,
    E2EE_MAX_SESSIONS,
    E2EE_PAIR_CIPHERTEXT_HEADER,
    E2EE_PROTOCOL_VERSION,
    E2EE_SESSION_HEADER,
    E2EE_SESSION_TTL_SECONDS,
    E2EESession,
    E2EESessionStore,
    get_e2ee_session_store,
    parse_envelope,
)

__all__ = [
    "DaemonKeypair",
    "E2EECryptoError",
    "E2EE_CONTENT_TYPE",
    "E2EE_MAX_SESSIONS",
    "E2EE_PAIR_CIPHERTEXT_HEADER",
    "E2EE_PROTOCOL_VERSION",
    "E2EE_SESSION_HEADER",
    "E2EE_SESSION_TTL_SECONDS",
    "E2EESession",
    "E2EESessionStore",
    "FrameContext",
    "FrameKind",
    "HANDSHAKES_PER_MINUTE",
    "HandshakeError",
    "SealedResponse",
    "admit_handshake",
    "b64url_decode",
    "b64url_encode",
    "generate_keypair",
    "get_e2ee_session_store",
    "load_or_create_daemon_keypair",
    "parse_envelope",
    "public_key_b64",
    "public_key_from_b64",
]
