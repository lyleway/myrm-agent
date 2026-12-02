"""Shared helpers for pairing deep links and absolute mobile URLs.

[INPUT]
- app.remote_access.e2ee.keystore::load_or_create_daemon_keypair (POS: The desktop's static E2EE key)
- app.core.infra.ingress::resolve_mobile_link_base (POS: Base of links a phone opens: connected relay, else running tunnel, else ingress, else the LAN address of the frontend)
- app.remote_access.pairing::BROWSER_TAKEOVER_PURPOSE (POS: Pairing purpose of the browser takeover link)

[OUTPUT]
- mobile_path_for_pairing_token: Mobile path plus the ``#e2ee=<desktop key>&pair=<token>`` fragment
- mobile_url_for_path: Absolute URL of such a path on the base a phone can reach

[POS]
Keep pairing path/url derivation in one place so router responses and
server-side takeover SSE enrichment stay consistent. The token and the desktop key travel in the fragment:
a fragment is never sent to a server, a tunnel or a relay, so only the page itself reads them.
"""

from __future__ import annotations

from urllib.parse import urlencode

from app.core.infra.ingress import resolve_mobile_link_base
from app.remote_access.e2ee.keystore import load_or_create_daemon_keypair
from app.remote_access.pairing import BROWSER_TAKEOVER_PURPOSE


def pairing_fragment(token: str) -> str:
    """The ``#e2ee=<desktop key>&pair=<token>`` end of a link a phone opens.

    The key in the link also pins which desktop the phone talks to, so a link opened through an untrusted
    path (a relay, a tunnel) cannot be answered by a different key.
    """
    return "#" + urlencode({"e2ee": load_or_create_daemon_keypair().public_key_b64, "pair": token})


def mobile_path_for_pairing_token(*, token: str, purpose: str, chat_id: str | None) -> str:
    """Build mobile deep-link path (with the pairing fragment) for a pairing token."""
    if chat_id and purpose == BROWSER_TAKEOVER_PURPOSE:
        path = f"/mobile/takeover/{chat_id}"
    elif chat_id:
        path = f"/mobile/status/{chat_id}"
    else:
        path = "/mobile"
    return f"{path}{pairing_fragment(token)}"


async def mobile_url_for_path(mobile_path: str) -> str | None:
    """Resolve absolute mobile URL for a deep-link path when ingress is known."""
    base = await resolve_mobile_link_base()
    if not base:
        return None
    normalized_path = mobile_path if mobile_path.startswith("/") else f"/{mobile_path}"
    return f"{base}{normalized_path}"


__all__ = ["mobile_path_for_pairing_token", "mobile_url_for_path", "pairing_fragment"]
