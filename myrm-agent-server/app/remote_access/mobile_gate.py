"""Mobile remote API access gate: pair token or WebUI session for a phone that reaches this host over a network.

[POS]
Path- and method-scoped pair token and session authorization for mobile hub APIs, and the identity a pair credential
grants: remote-exposed sources and the LAN or tailnet sources of a host that asks for sign-in are admitted by it. A pair
token reaches the gate only sealed inside an E2EE session; the one thing an address may carry is the voice ticket of a
WebSocket handshake. Cron/Tasks and native push device registration expose only exact operations to the hub-list token;
their prefixes stay closed and write methods never share a read path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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
E2EE_BOOTSTRAP_AUTH_SOURCE = "e2ee_bootstrap"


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


WEB_PUSH_PATHS = frozenset(
    {
        "/api/v1/web-push/vapid-key",
        "/api/v1/web-push/subscribe",
        "/api/v1/web-push/unsubscribe",
    }
)

MOBILE_PUSH_REGISTER_PATH = "/api/v1/remote-access/mobile/push/register"
MOBILE_PUSH_UNREGISTER_PATH = "/api/v1/remote-access/mobile/push/unregister"
MOBILE_PUSH_DEVICE_PATHS = frozenset({MOBILE_PUSH_REGISTER_PATH, MOBILE_PUSH_UNREGISTER_PATH})

# Exact Cron/Tasks operations a hub-list token may reach: read-only lists, an explicit trigger and lifecycle controls.
# The prefixes themselves stay closed, so create/update/delete, delivery tests and run history are unreachable.
_CRON_LIST_PATH = "/api/v1/cron/"
_TASKS_LIST_PATH = "/api/v1/tasks"
_JOB_SEGMENT = r"[A-Za-z0-9_-]{1,128}"
# A task id may contain dots and colons but cannot be a bare relative segment; this keeps dot-segment tricks out.
_TASK_SEGMENT = r"[A-Za-z0-9:_-][A-Za-z0-9._:-]{0,127}"
_CRON_CONTROL_PATH = re.compile(rf"^/api/v1/cron/{_JOB_SEGMENT}/(?:trigger|pause|resume)$")
_TASK_CONTROL_PATH = re.compile(rf"^/api/v1/tasks/{_TASK_SEGMENT}/(?:cancel|retry)$")


def is_mobile_cron_tasks_path(path: str) -> bool:
    """True only for the exact Cron/Tasks list, trigger and start/stop paths, never their broader prefixes."""
    if path in (_CRON_LIST_PATH, _TASKS_LIST_PATH):
        return True
    return _CRON_CONTROL_PATH.match(path) is not None or _TASK_CONTROL_PATH.match(path) is not None


def is_mobile_push_device_path(path: str) -> bool:
    """True for the paired-device native push token register and unregister endpoints."""
    return path in MOBILE_PUSH_DEVICE_PATHS


def mobile_path_method_allowed(path: str, method: str | None) -> bool:
    """Whether ``method`` may reach a method-scoped mobile endpoint; legacy paths remain method-agnostic.

    ``method=None`` is the path-only view used by pure path checks; every request path passes its real method.
    """
    if method is None:
        return True
    verb = method.upper()
    if path in (_CRON_LIST_PATH, _TASKS_LIST_PATH):
        return verb == "GET"
    if _CRON_CONTROL_PATH.match(path) or _TASK_CONTROL_PATH.match(path):
        return verb == "POST"
    if is_mobile_push_device_path(path):
        return verb == "POST"
    return True


def is_mobile_remote_api_path(path: str) -> bool:
    """Return True when the path is used by the mobile Hub / Status control surface."""
    if path in WEB_PUSH_PATHS:
        return True
    if path.startswith("/api/v1/remote-access/"):
        if path.startswith("/api/v1/remote-access/pairing-token"):
            return False
        if path.startswith("/api/v1/remote-access/e2ee/"):
            return False
        if path.startswith("/api/v1/remote-access/mobile/push/"):
            return is_mobile_push_device_path(path)
        return True
    if path.startswith("/api/v1/agents/chat/") and path.endswith(_MOBILE_CHAT_SCOPED_SUFFIXES):
        return True
    if path == "/api/v1/agents/agent-stream":
        return True
    if path.startswith("/api/v1/agents/chats/") and (path.endswith("/steer") or path.endswith("/cancel")):
        return True
    if path.startswith("/api/v1/chats/"):
        return True
    if is_mobile_cron_tasks_path(path):
        return True
    return False


def is_mobile_remote_ws_path(path: str) -> bool:
    """Return True for WebSocket endpoints used by the mobile remote control surface (the address a browser opens, API prefix included)."""
    return path.startswith("/api/v1/ws/stt/")


def is_mobile_remote_control_path(path: str) -> bool:
    """HTTP or WS paths that accept mobile pair tokens."""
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
    """The E2EE handshake is admitted without a pair token: it is what creates the session a token travels in."""
    return path == E2EE_HANDSHAKE_PATH


def is_mobile_remote_pairing_path(path: str) -> bool:
    """Pairing issue/refresh/voice-ticket endpoints used by the mobile Hub token lifecycle."""
    return path in (MOBILE_PAIRING_ISSUE_PATH, MOBILE_PAIRING_REFRESH_PATH, MOBILE_WS_TICKET_PATH)


def _purpose_allows_path(purpose: str, path: str, method: str | None) -> bool:
    # Device-wide operations belong to the hub-list credential only; a chat-scoped control token never reaches them.
    if is_mobile_cron_tasks_path(path) or is_mobile_push_device_path(path):
        return purpose == MOBILE_HUB_LIST_PURPOSE and mobile_path_method_allowed(path, method)
    if purpose == MOBILE_HUB_LIST_PURPOSE:
        return path in (
            MOBILE_SESSIONS_PATH,
            MOBILE_SPAWN_OPTIONS_PATH,
            MOBILE_SPAWN_PATH,
            MOBILE_PAIRING_ISSUE_PATH,
            MOBILE_PAIRING_REFRESH_PATH,
            NODE_EVENTS_PATH,
            *WEB_PUSH_PATHS,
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


def pair_token_authorizes_path(token: str | None, path: str, method: str | None = None) -> bool:
    """Validate pair token signature/expiry, purpose, method and chat_id binding for ``path``."""
    parsed = parse_pairing_token(token)
    if parsed is None:
        return False
    purpose = parsed.get("purpose")
    if not isinstance(purpose, str) or not _purpose_allows_path(purpose, path, method):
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


@dataclass(frozen=True, slots=True)
class PairIdentity:
    """What the E2EE handshake or a pair credential entitles a request to."""

    auth_source: str
    bound_chat_id: str | None = None


def resolve_pair_identity(path: str, pair_token: str | None, method: str | None = None) -> PairIdentity | None:
    """Admit the E2EE handshake, or a request whose pair token or voice ticket authorizes its path and method.

    The handshake needs no credential: it is what creates the session a token can travel in.
    """
    if is_e2ee_bootstrap_path(path):
        return PairIdentity(auth_source=E2EE_BOOTSTRAP_AUTH_SOURCE)
    if not (is_mobile_remote_control_path(path) or is_mobile_remote_pairing_path(path)):
        return None
    if not pair_token_authorizes_path(pair_token, path, method):
        return None
    body = parse_pairing_token(pair_token)
    bound = body.get("chat_id") if body is not None else None
    return PairIdentity(auth_source=PAIR_TOKEN_AUTH_SOURCE, bound_chat_id=bound if isinstance(bound, str) else None)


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
    raw_method = getattr(request, "method", None)
    method = raw_method if isinstance(raw_method, str) else None
    trust_zone = getattr(state, "trust_zone", None)
    pair_token = resolve_request_pair_token(request)
    if requires_mobile_remote_gate(trust_zone=trust_zone, path=path):
        session_user = getattr(state, "session_username", None)
        pair_ok = bool(pair_token and pair_token_authorizes_path(pair_token, path, method))
        if not pair_ok and not session_user:
            raise HTTPException(status_code=401, detail="Valid pairing token or WebUI session required")
    elif strict_pair and pair_token and not pair_token_authorizes_path(pair_token, path, method):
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
    "E2EE_BOOTSTRAP_AUTH_SOURCE",
    "E2EE_HANDSHAKE_PATH",
    "MOBILE_PAIRING_ISSUE_PATH",
    "MOBILE_PAIRING_REFRESH_PATH",
    "MOBILE_PUSH_DEVICE_PATHS",
    "MOBILE_PUSH_REGISTER_PATH",
    "MOBILE_PUSH_UNREGISTER_PATH",
    "MOBILE_SESSIONS_PATH",
    "MOBILE_SPAWN_OPTIONS_PATH",
    "MOBILE_SPAWN_PATH",
    "MOBILE_WS_TICKET_PATH",
    "NODE_EVENTS_PATH",
    "PAIR_TOKEN_AUTH_SOURCE",
    "WS_TICKET_PARAM",
    "WEB_PUSH_PATHS",
    "PairIdentity",
    "admitted_by_pair_token",
    "resolve_pair_identity",
    "resolve_request_pair_token",
    "ws_ticket_from_query",
    "is_e2ee_bootstrap_path",
    "is_mobile_cron_tasks_path",
    "is_mobile_push_device_path",
    "is_mobile_remote_api_path",
    "is_mobile_remote_control_path",
    "is_mobile_remote_pairing_path",
    "is_mobile_takeover_snapshot_path",
    "is_mobile_remote_ws_path",
    "mobile_path_method_allowed",
    "pair_token_authorizes_path",
    "pair_token_grants_access",
    "require_mobile_pair_chat_access",
    "require_remote_access_gate",
    "requires_mobile_remote_gate",
]
