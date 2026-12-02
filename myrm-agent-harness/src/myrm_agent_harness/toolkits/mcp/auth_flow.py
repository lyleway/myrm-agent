"""The credentials an HTTP MCP server's requests carry, asked of its auth provider as the requests go out.

[INPUT]
- client::MCPServerConfigProtocol (POS: MCP client management layer; the protocol of the server config whose static headers are read)
- config::MCPAuthProvider (POS: the business layer's source of a server's credential headers)
- config_scan_patterns::SECRET_REF_PREFIX (POS: marks a header value that is a ``{{secret:KEY}}`` reference)

[OUTPUT]
- ProviderAuth: the ``httpx2`` auth flow of both HTTP transports; every request carries what the provider gives,
  reused for a few seconds, and a request the server refuses is sent again once when the provider has a different
  answer by then
- static_headers: the headers of a server config that are the same for every request

[POS]
MCP transport layer. A session lives for minutes to hours and its credentials change inside that time (a secret edited
or deleted, an OAuth token renewed or revoked), so they are not fixed when the session opens. The cache window bounds
how late a change reaches a session the server has not refused yet; a refusal bypasses it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING

import httpx2

from .config_scan_patterns import SECRET_REF_PREFIX

if TYPE_CHECKING:
    from .client import MCPServerConfigProtocol
    from .config import MCPAuthProvider

logger = logging.getLogger(__name__)

# Seconds the provider's answer is reused. This is the longest a changed or deleted credential can go unnoticed by a
# session whose requests the server still accepts.
_CACHE_TTL_S = 5.0
_UNAUTHORIZED = 401
_HTTP_TRANSPORTS = ("sse", "streamable_http")


class ProviderAuth(httpx2.Auth):
    """Present the auth provider's current headers on every request of one transport client.

    Concurrent requests share one question to the provider. A ``401`` is the server saying the credential it was shown
    is no good: the provider is asked again at once, and the request is sent again, once, when the answer differs from
    what was refused. When it does not, there is nothing better to send, the refusal goes to the caller (it is what
    tells the user to re-authorize), and the same refused credential is not chased again until the server accepts a
    request or the window ends. Only a ``401`` is sent again: it is answered before the server runs anything, which a
    timeout or a ``5xx`` is not.
    """

    def __init__(
        self,
        provider: MCPAuthProvider,
        server_name: str,
        server_url: str,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._provider = provider
        self._server_name = server_name
        self._server_url = server_url
        self._clock = clock
        self._ttl = _CACHE_TTL_S
        self._lock = asyncio.Lock()
        self._headers: dict[str, str] = {}
        self._valid_until = float("-inf")
        # The answer the server refused and a second question did not change; ``None`` once the server accepts a request.
        self._refused: dict[str, str] | None = None

    async def async_auth_flow(self, request: httpx2.Request) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        # A refused request is sent again, so its body must be readable twice.
        await request.aread()
        sent = await self._current()
        request.headers.update(sent)
        response = yield request
        if response.status_code != _UNAUTHORIZED:
            if response.is_success:
                self._refused = None
            return
        renewed = await self._renewed_after_refusal(sent)
        if renewed is None:
            return
        for name in sent.keys() - renewed.keys():
            del request.headers[name]
        request.headers.update(renewed)
        response = yield request
        if response.is_success:
            self._refused = None
        elif response.status_code == _UNAUTHORIZED:
            self._refused = renewed

    def _fresh(self) -> bool:
        return self._clock() < self._valid_until

    async def _current(self) -> dict[str, str]:
        """The headers to present now: the last answer while it is fresh, else one new question for all waiters."""
        if self._fresh():
            return self._headers
        async with self._lock:
            if not self._fresh():
                await self._ask()
            return self._headers

    async def _renewed_after_refusal(self, sent: dict[str, str]) -> dict[str, str] | None:
        """The headers to send instead of *sent*, which the server refused; ``None`` when there is nothing new."""
        async with self._lock:
            if self._headers != sent and self._fresh():
                return self._headers
            if self._refused == sent:
                return None
            await self._ask()
            if self._headers == sent:
                self._refused = sent
                return None
            return self._headers

    async def _ask(self) -> None:
        """Ask the provider and keep its answer; a provider that fails is answered for with no headers."""
        try:
            self._headers = dict(await self._provider.get_auth_headers(self._server_name, self._server_url))
        except Exception:
            logger.warning(
                "Auth provider of MCP server '%s' failed; its requests go out without the provider's headers",
                self._server_name,
                exc_info=True,
            )
            self._headers = {}
        self._valid_until = self._clock() + self._ttl


def static_headers(config: MCPServerConfigProtocol) -> dict[str, str]:
    """The headers a server's requests carry whatever the provider says; none for a server that is not HTTP.

    With an auth provider, a header whose value is a ``{{secret:KEY}}`` reference is the provider's to supply: it gives
    the resolved value, or leaves the header out when the secret is missing. The reference itself is never sent.
    """
    if config.type not in _HTTP_TRANSPORTS:
        return {}
    headers = dict(config.headers or {})
    if getattr(config, "auth_provider", None) is None:
        return headers
    return {name: value for name, value in headers.items() if SECRET_REF_PREFIX not in value}
