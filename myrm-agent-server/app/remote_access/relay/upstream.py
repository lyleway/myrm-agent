"""The call into this machine's WebUI that answers one phone request.

[INPUT]
- httpx (POS: streaming HTTP client)

[OUTPUT]
- Upstream: one pooled client for the local WebUI; ``open`` starts a request and returns its streaming response
- HEAD_TIMEOUT_SECONDS: how long the WebUI may take to answer

[POS]
The WebUI is the same process tree the Cloudflare tunnel exposes (pages, plus ``/api`` forwarded to the server), so
the relay path inherits whatever routing and middleware it has. The client never follows redirects (the phone's
browser does), never reads proxy settings from the environment (this is loopback), and never decodes the body: the
phone negotiated the encoding with the WebUI directly, so bytes pass through as they came.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from app.remote_access.relay.protocol import Headers

# The relay itself gives up on a silent desktop after 120 s; this bound is a little longer so the relay's verdict
# (with its bilingual page) is the one the phone sees. It spans the upload as well as the WebUI's work.
HEAD_TIMEOUT_SECONDS = 150.0
_MAX_CONNECTIONS = 64
_KEEPALIVE_CONNECTIONS = 16
# Reading has no deadline: event streams are quiet between events and the relay enforces its own idle limit.
_TIMEOUT = httpx.Timeout(connect=5.0, read=None, write=60.0, pool=10.0)


class Upstream:
    def __init__(self, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=_TIMEOUT,
            limits=httpx.Limits(max_connections=_MAX_CONNECTIONS, max_keepalive_connections=_KEEPALIVE_CONNECTIONS),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def open(self, method: str, target: str, headers: Headers, body: AsyncIterator[bytes] | None) -> httpx.Response:
        """Send the request and return once the response head is in; the caller streams and closes the response."""
        # Policy lets only ASCII values through; bytes keep the client from guessing an encoding for them.
        wire = [(name.encode("ascii"), value.encode("ascii")) for name, value in headers]
        request = self._client.build_request(method, target, headers=wire, content=body)
        return await self._client.send(request, stream=True)

    async def close(self) -> None:
        await self._client.aclose()
