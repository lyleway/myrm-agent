"""The address of this machine's frontend on the local network, for a phone on the same Wi-Fi.

[INPUT]
- app.core.infra.frontend_port::frontend_port (POS: the port a browser reaches the SPA on, when this process serves it)
- myrm_agent_harness.utils::get_local_ip (POS: the machine's private LAN address, "" when it has none)

[OUTPUT]
- resolve_lan_link_base: ``http://<LAN address>:<frontend port>`` when the frontend answers there, else ""

[POS]
Last tier of the base a phone opens for the mobile pages (``ingress.resolve_mobile_link_base``), used when no relay,
tunnel or ingress exists. A link is only handed out when something answers on that exact address: the server binds loopback unless remote
access is on, and a link to an address nobody listens on is worse than no link, because the page then falls back to
its own origin or tells the person what to switch on. The connect proves the bind, not the
route: a router that isolates Wi-Fi clients or a firewall can still stop the phone, and nothing on this machine can see that.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from myrm_agent_harness.utils import get_local_ip

from app.core.infra.frontend_port import frontend_port

logger = logging.getLogger(__name__)

# The address is this machine's own, so an answer comes back at once; the limit only bounds a firewall that drops.
_CONNECT_TIMEOUT_SECONDS = 0.5


async def _accepts_connections(host: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=_CONNECT_TIMEOUT_SECONDS)
    except OSError:  # a refused connection and the timeout alike: TimeoutError is an OSError
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


async def resolve_lan_link_base() -> str:
    """The LAN base URL of the frontend when a phone on the same network could open it, else ""."""
    port = frontend_port()
    if port is None:
        return ""
    address = await asyncio.to_thread(get_local_ip)
    if not address:
        return ""
    if not await _accepts_connections(address, port):
        logger.debug("No LAN link: nothing answers at %s:%d (is remote access on?)", address, port)
        return ""
    return f"http://{address}:{port}"


__all__ = ["resolve_lan_link_base"]
