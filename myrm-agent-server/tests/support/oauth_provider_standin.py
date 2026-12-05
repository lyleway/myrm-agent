"""@input: base64, hashlib, http.server, json, secrets, threading, urllib.parse (stdlib)
@output: ACCESS_TOKEN, LoopbackOAuthProvider (authorization_endpoint, token_endpoint, token_requests)
@pos: [T] An OAuth 2.0 authorization-code provider with PKCE on loopback, strict the way a real provider is: its authorization endpoint sends the browser back to the redirect URI with a code or with the user's refusal, and its token endpoint redeems a code once, and only for the verifier whose challenge the code was issued for. A test starts an authorization attempt against it, lets the browser follow the whole redirect to the callback, and reads from token_requests whether, and how often, the code was presented.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Literal, Self
from urllib.parse import parse_qs, urlencode, urlsplit

ACCESS_TOKEN = "e2e-access-token"

_REQUIRED_AUTHORIZATION_PARAMS = frozenset({"client_id", "redirect_uri", "state", "code_challenge"})


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _fields(raw: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(raw, keep_blank_values=True).items()}


class LoopbackOAuthProvider:
    """``GET /authorize`` and ``POST /token`` of an authorization-code provider with PKCE (S256), on loopback.

    ``/authorize`` answers a well-formed request by redirecting to its ``redirect_uri`` with ``state`` and either a
    fresh ``code`` (``decision="grant"``) or ``error=access_denied`` with ``explanation`` (``decision="deny"``); a
    request without ``response_type=code``, the S256 method or the parameters of ``_REQUIRED_AUTHORIZATION_PARAMS``
    answers 400. ``/token`` answers ``ACCESS_TOKEN`` for a code it issued and has not redeemed, presented with the
    verifier of its challenge and the ``client_id`` and ``redirect_uri`` of the request it was issued for, and 400
    ``invalid_grant`` for anything else; a code is spent by being presented, whatever the answer. ``token_requests``
    lists the form of every token request in order, so its length is how many times a code was presented.
    """

    def __init__(self, *, decision: Literal["grant", "deny"] = "grant", explanation: str = "") -> None:
        token_requests: list[dict[str, str]] = []
        # code -> (code_challenge, client_id, redirect_uri) of the authorization request it was issued for
        grants: dict[str, tuple[str, str, str]] = {}

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                url = urlsplit(self.path)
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
                if decision == "grant":
                    code = secrets.token_urlsafe(16)
                    grants[code] = (query["code_challenge"], query["client_id"], query["redirect_uri"])
                    result = {"code": code, "state": query["state"]}
                else:
                    result = {"error": "access_denied", "error_description": explanation, "state": query["state"]}
                self._answer(302, b"", "text/plain", location=f"{query['redirect_uri']}?{urlencode(result)}")

            def do_POST(self) -> None:
                form = _fields(self.rfile.read(int(self.headers.get("content-length", "0"))).decode())
                token_requests.append(form)
                grant = grants.pop(form.get("code", ""), None)
                presented = (_s256(form.get("code_verifier", "")), form.get("client_id"), form.get("redirect_uri"))
                if urlsplit(self.path).path == "/token" and grant == presented:
                    token = {"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3600}
                    self._answer(200, json.dumps(token).encode(), "application/json")
                else:
                    self._answer(400, json.dumps({"error": "invalid_grant"}).encode(), "application/json")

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

        self.token_requests = token_requests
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

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
