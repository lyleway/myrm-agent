"""@input: base64, hashlib, http.server, json, secrets, socket, threading, time, urllib.parse (stdlib)
@output: ACCESS_TOKEN, REFRESH_TOKEN, USER_EMAIL, LoopbackOAuthProvider (authorization_endpoint, token_endpoint, userinfo_endpoint, authorization_requests, token_requests, userinfo_requests), unanswered_endpoint
@pos: [T] An OAuth 2.0 authorization-code provider with PKCE on loopback, strict the way a real provider is: its authorization endpoint sends the browser back to the redirect URI with a code or with the user's refusal, its token endpoint redeems a code once, and only for the verifier whose challenge the code was issued for, and its userinfo endpoint answers only the access token it issued. A test starts an authorization attempt against it, lets the browser follow the whole redirect to the callback, and reads from authorization_requests, token_requests and userinfo_requests what the product asked of it, and how often. unanswered_endpoint is the token endpoint of a provider that is down.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Literal, Self
from urllib.parse import parse_qs, urlencode, urlsplit

ACCESS_TOKEN = "e2e-access-token"
REFRESH_TOKEN = "e2e-refresh-token"
USER_EMAIL = "e2e-user@example.test"

_REQUIRED_AUTHORIZATION_PARAMS = frozenset({"client_id", "redirect_uri", "state", "code_challenge"})


def unanswered_endpoint() -> str:
    """A token endpoint nobody listens on: its port was free a moment ago."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}/token"


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _fields(raw: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(raw, keep_blank_values=True).items()}


class LoopbackOAuthProvider:
    """``GET /authorize``, ``POST /token`` and ``GET /userinfo`` of an authorization-code provider with PKCE (S256), on loopback.

    ``/authorize`` answers a well-formed request by redirecting to its ``redirect_uri`` with ``state`` and either a
    fresh ``code`` (``decision="grant"``) or ``error=access_denied`` whose ``error_description`` is ``explanation``
    (``decision="deny"``); a request without ``response_type=code``, the S256 method or the parameters of
    ``_REQUIRED_AUTHORIZATION_PARAMS`` answers 400.

    ``/token`` answers ``ACCESS_TOKEN`` and ``REFRESH_TOKEN``, and the ``scope`` the authorization asked for, to a code
    it issued and has not redeemed, presented with the verifier of its challenge and the ``client_id`` and
    ``redirect_uri`` of the request it was issued for, and 400 ``invalid_grant`` to anything else. A code is spent by
    being presented, whatever the answer, and the answer comes ``token_delay`` seconds after the request.

    ``/userinfo`` answers ``USER_EMAIL`` to the bearer ``ACCESS_TOKEN`` and 401 to anything else.

    ``authorization_requests`` lists the query of every well-formed authorization request, ``token_requests`` the form
    of every token request and ``userinfo_requests`` the ``Authorization`` header of every userinfo request, in order,
    so a length is how many times the product asked.
    """

    def __init__(self, *, decision: Literal["grant", "deny"] = "grant", explanation: str = "", token_delay: float = 0.0) -> None:
        authorization_requests: list[dict[str, str]] = []
        token_requests: list[dict[str, str]] = []
        userinfo_requests: list[str] = []
        # code -> ((code_challenge, client_id, redirect_uri), scope) of the authorization request it was issued for
        grants: dict[str, tuple[tuple[str, str, str], str]] = {}

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                url = urlsplit(self.path)
                if url.path == "/userinfo":
                    self._answer_userinfo()
                    return
                query = _fields(url.query)
                well_formed = (
                    url.path == "/authorize"
                    and query.get("response_type") == "code"
                    and query.get("code_challenge_method") == "S256"
                    and _REQUIRED_AUTHORIZATION_PARAMS <= query.keys()
                )
                if not well_formed:
                    self._answer(400, b"invalid_request", "text/plain")
                    return
                authorization_requests.append(query)
                if decision == "grant":
                    code = secrets.token_urlsafe(16)
                    bound_to = (query["code_challenge"], query["client_id"], query["redirect_uri"])
                    grants[code] = (bound_to, query.get("scope", ""))
                    result = {"code": code, "state": query["state"]}
                else:
                    result = {"error": "access_denied", "error_description": explanation, "state": query["state"]}
                self._answer(302, b"", "text/plain", location=f"{query['redirect_uri']}?{urlencode(result)}")

            def do_POST(self) -> None:
                form = _fields(self.rfile.read(int(self.headers.get("content-length", "0"))).decode())
                token_requests.append(form)
                grant = grants.pop(form.get("code", ""), None)
                presented = (_s256(form.get("code_verifier", "")), form.get("client_id"), form.get("redirect_uri"))
                time.sleep(token_delay)
                if urlsplit(self.path).path == "/token" and grant is not None and grant[0] == presented:
                    token = {
                        "access_token": ACCESS_TOKEN,
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        "refresh_token": REFRESH_TOKEN,
                    }
                    if grant[1]:
                        token["scope"] = grant[1]
                    self._answer(200, json.dumps(token).encode(), "application/json")
                else:
                    self._answer(400, json.dumps({"error": "invalid_grant"}).encode(), "application/json")

            def _answer_userinfo(self) -> None:
                authorization = self.headers.get("authorization", "")
                userinfo_requests.append(authorization)
                if authorization == f"Bearer {ACCESS_TOKEN}":
                    self._answer(200, json.dumps({"email": USER_EMAIL}).encode(), "application/json")
                else:
                    self._answer(401, json.dumps({"error": "invalid_token"}).encode(), "application/json")

            def _answer(self, status: int, body: bytes, content_type: str, *, location: str | None = None) -> None:
                self.send_response(status)
                self.send_header("content-type", content_type)
                self.send_header("content-length", str(len(body)))
                if location is not None:
                    self.send_header("location", location)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                return

        self.authorization_requests = authorization_requests
        self.token_requests = token_requests
        self.userinfo_requests = userinfo_requests
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def _origin(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    @property
    def authorization_endpoint(self) -> str:
        return f"{self._origin}/authorize"

    @property
    def token_endpoint(self) -> str:
        return f"{self._origin}/token"

    @property
    def userinfo_endpoint(self) -> str:
        return f"{self._origin}/userinfo"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
