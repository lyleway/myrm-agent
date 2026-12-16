"""How a request's forwarding chain turns into admission and identity, through uvicorn's real proxy handling.

The frontend front door appends the TCP peer it saw to ``X-Forwarded-For`` (the visitor's own value stays first) and
forwards over loopback. uvicorn, which trusts only the declared proxies, takes the right-most undeclared hop as the
source; admission and identity then read that source. Each row is one chain exactly as the backend receives it.
"""

from __future__ import annotations

import pytest
from starlette.types import Message, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.core.security.auth.identity import LOCAL_USER_ID, ResolvedIdentity, resolve_identity_from_http_scope
from app.remote_access.trust_zone import AdmissionPath
from app.services.webui.protection_store import set_password_protection_enabled

pytestmark = pytest.mark.usefixtures("protected_webui")

_OWN = "127.0.0.1"
_PHONE = "10.203.80.168"
_LAN_PEER = "192.168.1.77"
_PROXY = "192.168.1.20"
_OUTSIDER = "203.0.113.7"
_TAILNET = "100.101.102.103"


async def _behind_front_door(chain: str, *, declared_proxy: str = "") -> ResolvedIdentity:
    """Identity of a request reaching the backend over loopback with `chain`, after uvicorn has chosen the source."""
    seen: Scope = {}

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.update(scope)

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(message: Message) -> None:
        return None

    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/agents",
        "client": ("127.0.0.1", 54321),
        "headers": [(b"host", b"127.0.0.1:8080"), (b"x-forwarded-for", chain.encode())],
    }
    trusted = ",".join(filter(None, ["127.0.0.1", declared_proxy]))
    await ProxyHeadersMiddleware(app, trusted_hosts=trusted)(scope, receive, send)
    return resolve_identity_from_http_scope(seen)


@pytest.mark.parametrize(
    ("chain", "declared_proxy", "source", "path", "signed_in"),
    [
        pytest.param(_OWN, "", _OWN, AdmissionPath.LOOPBACK_DIRECT, True, id="own-browser"),
        pytest.param(_PHONE, "", _PHONE, AdmissionPath.LAN_DIRECT, False, id="phone-on-the-lan"),
        pytest.param(f"{_OWN}, {_PHONE}", "", _PHONE, AdmissionPath.REMOTE_BIND, False, id="phone-claiming-to-be-this-machine"),
        pytest.param(f"{_OUTSIDER}, {_PHONE}", "", _PHONE, AdmissionPath.REMOTE_BIND, False, id="phone-relaying-an-outsider"),
        pytest.param(
            f"{_OUTSIDER}, {_PROXY}", "", _PROXY, AdmissionPath.REMOTE_BIND, False, id="outsider-behind-an-undeclared-proxy"
        ),
        pytest.param(
            f"{_LAN_PEER}, {_PROXY}", "", _PROXY, AdmissionPath.REMOTE_BIND, False, id="lan-visitor-behind-an-undeclared-proxy"
        ),
        pytest.param(
            f"{_LAN_PEER}, {_PROXY}", _PROXY, _LAN_PEER, AdmissionPath.LAN_DIRECT, False, id="lan-visitor-behind-a-declared-proxy"
        ),
        pytest.param(
            f"{_OUTSIDER}, {_PROXY}", _PROXY, _OUTSIDER, AdmissionPath.REMOTE_BIND, False, id="outsider-behind-a-declared-proxy"
        ),
        pytest.param(
            f"{_OUTSIDER}, {_OWN}", "", _OUTSIDER, AdmissionPath.REMOTE_BIND, False, id="outsider-behind-a-same-machine-tunnel"
        ),
        pytest.param(
            f"{_LAN_PEER}, {_OWN}", "", _LAN_PEER, AdmissionPath.LAN_DIRECT, False, id="lan-visitor-behind-a-same-machine-proxy"
        ),
        pytest.param(f"{_TAILNET}, {_OWN}", "", _TAILNET, AdmissionPath.TAILSCALE_DIRECT, False, id="tailnet-peer-behind-serve"),
        pytest.param(
            f"{_OUTSIDER}, {_TAILNET}", "", _TAILNET, AdmissionPath.REMOTE_BIND, False, id="tailnet-device-relaying-an-outsider"
        ),
    ],
)
async def test_the_chain_the_front_door_forwards_decides_where_the_request_counts_as_coming_from(
    chain: str, declared_proxy: str, source: str, path: AdmissionPath, signed_in: bool
) -> None:
    identity = await _behind_front_door(chain, declared_proxy=declared_proxy)

    assert (identity.client_ip, identity.admission_path) == (source, path.value)
    assert (identity.user_id == LOCAL_USER_ID) is signed_in


async def test_a_phone_on_the_lan_is_signed_in_when_the_computer_has_no_password() -> None:
    set_password_protection_enabled(False)

    identity = await _behind_front_door(_PHONE)

    assert identity.admission_path == AdmissionPath.LAN_DIRECT.value
    assert identity.user_id == LOCAL_USER_ID
