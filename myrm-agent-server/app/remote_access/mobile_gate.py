"""Mobile remote API access gate: pair token or WebUI session on remote-exposed paths.

[POS]
Path-scoped pair token and session authorization for mobile hub APIs. A pair token reaches the gate only sealed inside
an E2EE session; the one thing an address may carry is the voice ticket of a WebSocket handshake.
"""

from __future__ import annotations

from urllib.parse import parse_qs

from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    parse_pairing_token,
)
from app.remote_access.trust_zone import TrustZone

WS_TICKET_PARAM = "ticket"
# The ``auth_source`` the identity layer records for a request or handshake admitted on a pair token or voice ticket.
PAIR_TOKEN_AUTH_SOURCE = "pair_token"


def admitted_by_pair_token(connection: object) -> bool:
    """True when the identity layer admitted ``connection`` on a pair token or voice ticket, not on ambient trust (loopback, session)."""
    return getattr(getattr(connection, "state", None), "auth_source", None) == PAIR_TOKEN_AUTH_SOURCE


def resolve_request_pair_token(request: object) -> str | None:
    """The pair token the request's E2EE session carried; nothing else (header, query) counts as a pair token."""
    state = getattr(request, "state", None)
    token = getattr(state, "e2ee_pair_token", None)
    if isinstance(token, str) and token.strip():
        return token.strip()
    return None


def ws_ticket_from_query(query_string: str) -> str | None:
    """The voice ticket in a WebSocket address; a token of any other purpose in that slot is not a ticket."""
    values = parse_qs(query_string.lstrip("?")).get(WS_TICKET_PARAM)
    ticket = values[0].strip() if values else ""
    body = parse_pairing_token(ticket)
    return ticket if body is not None and body["purpose"] == MOBILE_WS_PURPOSE else None


# Reads under /agents/chat/<id>/ that a pair token bound to that chat may make: the live stream and the turn state a reloaded page samples.
_MOBILE_CHAT_SCOPED_SUFFIXES = ("/attach", "/turn-state")


def is_mobile_remote_api_path(path: str) -> bool:
    """Return True when the path is used by the mobile Hub / Status control surface."""
    if path.startswith("/api/v1/remote-access/"):
        if path.startswith("/api/v1/remote-access/pairing-token"):
            return False
        if path.startswith("/api/v1/remote-access/e2ee/"):
            return False
        return True
    if path.startswith("/api/v1/agents/chat/") and path.endswith(_MOBILE_CHAT_SCOPED_SUFFIXES):
        return True
    if path == "/api/v1/agents/agent-stream":
        return True
    if path.startswith("/api/v1/agents/chats/") and (path.endswith("/steer") or path.endswith("/cancel")):
        return True
    if path.startswith("/api/v1/chats/"):
        return True
    return False


def is_mobile_remote_ws_path(path: str) -> bool:
    """Return True for WebSocket endpoints used by the mobile remote control surface (the address a browser opens, API prefix included)."""
    return path.startswith("/api/v1/ws/stt/")


def is_mobile_remote_control_path(path: str) -> bool:
    """HTTP or WS paths that accept mobile pair tokens on remote-exposed admission."""
    return is_mobile_remote_api_path(path) or is_mobile_remote_ws_path(path)


_CHAT_ID_PATH_PREFIXES = (
    "/api/v1/agents/chat/",
    "/api/v1/agents/chats/",
    "/api/v1/chats/",
    "/api/v1/remote-access/mobile/takeover/",
)


def _chat_id_from_mobile_path(path: str) -> str | None:
    """Extract chat id segment from mobile-gated API paths, if present."""
    for prefix in _CHAT_ID_PATH_PREFIXES:
        if path.startswith(prefix):
            segment = path[len(prefix) :].split("/", 1)[0]
            if segment:
                return segment
    return None


MOBILE_SESSIONS_PATH = "/api/v1/remote-access/mobile/sessions"
MOBILE_SPAWN_OPTIONS_PATH = "/api/v1/remote-access/mobile/spawn-options"
MOBILE_SPAWN_PATH = "/api/v1/remote-access/mobile/spawn"
MOBILE_PAIRING_ISSUE_PATH = "/api/v1/remote-access/pairing-token"
MOBILE_PAIRING_REFRESH_PATH = "/api/v1/remote-access/pairing-token/refresh"
MOBILE_WS_TICKET_PATH = "/api/v1/remote-access/pairing-token/ws-ticket"
NODE_EVENTS_PATH = "/api/v1/remote-access/node/events"
E2EE_HANDSHAKE_PATH = "/api/v1/remote-access/e2ee/handshake"
_AGENT_STREAM_PATH = "/api/v1/agents/agent-stream"
_MOBILE_TAKEOVER_SNAPSHOT_SUFFIX = "/snapshot"


def is_mobile_takeover_snapshot_path(path: str) -> bool:
    return path.startswith("/api/v1/remote-access/mobile/takeover/") and path.endswith(_MOBILE_TAKEOVER_SNAPSHOT_SUFFIX)


def is_e2ee_bootstrap_path(path: str) -> bool:
    """The E2EE handshake is allowed before pair tokens on remote-exposed paths: it is what creates the session."""
    return path == E2EE_HANDSHAKE_PATH


def is_mobile_remote_pairing_path(path: str) -> bool:
    """Pairing issue/refresh/voice-ticket endpoints used by the mobile Hub token lifecycle."""
    return path in (MOBILE_PAIRING_ISSUE_PATH, MOBILE_PAIRING_REFRESH_PATH, MOBILE_WS_TICKET_PATH)


def _purpose_allows_path(purpose: str, path: str) -> bool:
    if purpose == MOBILE_HUB_LIST_PURPOSE:
        return path in (
            MOBILE_SESSIONS_PATH,
            MOBILE_SPAWN_OPTIONS_PATH,
            MOBILE_SPAWN_PATH,
            MOBILE_PAIRING_ISSUE_PATH,
            MOBILE_PAIRING_REFRESH_PATH,
            NODE_EVENTS_PATH,
        )
    if purpose == BROWSER_TAKEOVER_PURPOSE:
        return path in (
            MOBILE_PAIRING_REFRESH_PATH,
            _AGENT_STREAM_PATH,
        ) or is_mobile_takeover_snapshot_path(path)
    if purpose == MOBILE_WS_PURPOSE:
        return is_mobile_remote_ws_path(path)
    if purpose != MOBILE_HUB_CONTROL_PURPOSE:
        return False
    # A socket opens with a voice ticket; a control token is traded for one over the sealed channel and never rides an address.
    if path == MOBILE_SESSIONS_PATH or is_mobile_remote_ws_path(path):
        return False
    if is_mobile_remote_pairing_path(path):
        return True
    if not is_mobile_remote_control_path(path):
        return False
    return True


def pair_token_authorizes_path(token: str | None, path: str) -> bool:
    """Validate pair token signature/expiry, purpose, and chat_id binding for ``path``."""
    parsed = parse_pairing_token(token)
    if parsed is None:
        return False
    purpose = parsed.get("purpose")
    if not isinstance(purpose, str) or not _purpose_allows_path(purpose, path):
        return False
    bound_chat_id = parsed.get("chat_id")
    if purpose == MOBILE_HUB_LIST_PURPOSE:
        return bound_chat_id is None
    if not isinstance(bound_chat_id, str):
        return False
    if is_mobile_remote_pairing_path(path):
        return True
    path_chat_id = _chat_id_from_mobile_path(path)
    if path_chat_id is None:
        return is_mobile_remote_ws_path(path) or path == _AGENT_STREAM_PATH
    return path_chat_id == bound_chat_id


def pair_token_grants_access(token: str | None) -> bool:
    return parse_pairing_token(token) is not None


def requires_mobile_remote_gate(*, trust_zone: str | None, path: str) -> bool:
    return trust_zone == TrustZone.REMOTE_EXPOSED.value and is_mobile_remote_api_path(path)


def require_remote_access_gate(request: object, *, strict_pair: bool = True) -> None:
    """Enforce remote-exposed admission for a hub endpoint in one call.

    Remote zones demand a path-scoped pair token or a WebUI session; in any
    zone a presented pair token must still be valid when ``strict_pair``.
    """
    from fastapi import HTTPException

    state = getattr(request, "state", None)
    url = getattr(request, "url", None)
    path = str(getattr(url, "path", "")) if url is not None else ""
    trust_zone = getattr(state, "trust_zone", None)
    pair_token = resolve_request_pair_token(request)
    if requires_mobile_remote_gate(trust_zone=trust_zone, path=path):
        session_user = getattr(state, "session_username", None)
        pair_ok = bool(pair_token and pair_token_authorizes_path(pair_token, path))
        if not pair_ok and not session_user:
            raise HTTPException(status_code=401, detail="Valid pairing token or WebUI session required")
    elif strict_pair and pair_token and not pair_token_authorizes_path(pair_token, path):
        raise HTTPException(status_code=401, detail="Invalid or expired pairing token")


def require_mobile_pair_chat_access(request: object, chat_id: str | None) -> None:
    """Reject pair-token requests when ``chat_id`` does not match the scoped token binding."""
    from fastapi import HTTPException

    if not admitted_by_pair_token(request):
        return
    bound = getattr(getattr(request, "state", None), "pair_bound_chat_id", None)
    if not isinstance(bound, str):
        raise HTTPException(status_code=401, detail="Scoped pair token required")
    if not chat_id or bound != chat_id:
        raise HTTPException(status_code=401, detail="Pair token not authorized for this chat")


__all__ = [
    "E2EE_HANDSHAKE_PATH",
    "MOBILE_PAIRING_ISSUE_PATH",
    "MOBILE_PAIRING_REFRESH_PATH",
    "MOBILE_SESSIONS_PATH",
    "MOBILE_SPAWN_OPTIONS_PATH",
    "MOBILE_SPAWN_PATH",
    "MOBILE_WS_TICKET_PATH",
    "NODE_EVENTS_PATH",
    "PAIR_TOKEN_AUTH_SOURCE",
    "WS_TICKET_PARAM",
    "admitted_by_pair_token",
    "resolve_request_pair_token",
    "ws_ticket_from_query",
    "is_e2ee_bootstrap_path",
    "is_mobile_remote_api_path",
    "is_mobile_remote_control_path",
    "is_mobile_remote_pairing_path",
    "is_mobile_takeover_snapshot_path",
    "is_mobile_remote_ws_path",
    "pair_token_authorizes_path",
    "pair_token_grants_access",
    "require_mobile_pair_chat_access",
    "require_remote_access_gate",
    "requires_mobile_remote_gate",
]
