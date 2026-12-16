"""[INPUT]
- app.api.remote_access.router::e2ee_handshake (POS: the real route a phone opens its session with)
- app.remote_access.e2ee (POS: the daemon side of the remote-access E2EE protocol: its keypair and base64url codec)
- app.remote_access.relay.policy (POS: what the relay connector admits and the headers it forwards)
- app.remote_access.relay.protocol::OpenRequest (POS: the request a relay opens one exchange with: method, target, headers, peer)
- tests.support.e2ee_browser::E2EEBrowser (POS: the browser end of one E2EE session)

[OUTPUT]
- SealedPhone: a phone with an E2EE session to an app; its calls arrive through a tunnel, the relay connector, or straight from its own network
- serve_handshake(app): mount the real handshake route on a test app
- TUNNEL_HOST: the Host header of a request that came in through a quick tunnel
- TUNNEL_ORIGIN: the Origin a phone's browser sends from a page served through that tunnel
- VOICE_SOCKET: the path the server serves its streaming voice socket on, API prefix included (the address a browser opens)

[POS]
Test-only. A pair token reaches the server sealed inside an E2EE session, as a plain request from a loopback peer (the
tunnel daemon), forwarded by the relay connector, or sent by a phone on the host's own network. This drives all three with a
real handshake and real ciphertext, so tests of the gate, the auth layer and the routes see the requests a phone actually
sends. A direct phone is the ``TestClient`` itself: its peer address and the host it asks for are the client's.
"""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from starlette.testclient import TestClient

from app.api.remote_access.router import e2ee_handshake
from app.remote_access.e2ee import b64url_decode, b64url_encode, load_or_create_daemon_keypair
from app.remote_access.relay.policy import Ingress, admit, upstream_headers
from app.remote_access.relay.protocol import OpenRequest
from tests.support.e2ee_browser import E2EEBrowser

HANDSHAKE_PATH = "/api/v1/remote-access/e2ee/handshake"
TUNNEL_HOST = {"Host": "abc.trycloudflare.com"}
TUNNEL_ORIGIN = "https://abc.trycloudflare.com"
VOICE_SOCKET = "/api/v1/ws/stt/stream"
_RELAY = Ingress(host="phone.example.com", scheme="https")

Via = Literal["tunnel", "relay", "direct"]


def serve_handshake(app: FastAPI) -> None:
    app.add_api_route(HANDSHAKE_PATH, e2ee_handshake, methods=["POST"])


class SealedPhone:
    """One phone with its own E2EE session to the app behind ``client``, calling through a tunnel, the relay connector or directly."""

    def __init__(self, client: TestClient, via: Via = "tunnel") -> None:
        self._client = client
        self._via = via
        handshake, hello = E2EEBrowser.begin(load_or_create_daemon_keypair().public_key)
        response = client.post(
            HANDSHAKE_PATH,
            headers=self._arrive("POST", HANDSHAKE_PATH, [("content-type", "application/json")]),
            json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)},
        )
        assert response.status_code == 200
        self.browser = E2EEBrowser.finish(handshake, b64url_decode(response.json()["data"]["msg"]))

    def _arrive(self, method: str, path: str, phone: list[tuple[str, str]]) -> dict[str, str]:
        """The headers of a phone's request as the server receives them."""
        if self._via == "direct":
            return dict(phone)
        if self._via == "tunnel":
            return {**TUNNEL_HOST, **dict(phone)}
        request = OpenRequest(method=method, target=path, headers=phone, peer="203.0.113.7")
        assert admit(request) is None, "the relay does not forward this request"
        return dict(upstream_headers(request, _RELAY))

    def call(self, method: str, path: str, token: str | None = None, payload: object | None = None) -> tuple[int, object]:
        """One sealed request, the token (if any) in its sealed pair header; the status and the opened JSON answer."""
        route = path.partition("?")[0]  # the sealed frames bind the path, not the query
        phone, content = self.browser.request_parts(method, route, token, payload)
        response = self._client.request(method, path, headers=self._arrive(method, path, phone), content=content)
        return response.status_code, self.browser.open_json(method, route, response.content)
