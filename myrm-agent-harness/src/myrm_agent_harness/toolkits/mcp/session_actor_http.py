"""HTTP transport targets (SSE and streamable HTTP) for MCPSessionActor.

[INPUT]
- client::MCPClientManager (POS: the single construction point of the MCP HTTP clients: TLS, timeouts, redirect guard)
- auth_flow::ProviderAuth (POS: the credentials every request carries, asked of the auth provider as requests go out)
- auth_state::MCPAuthState (POS: the server's refusal state fed by the transport's responses)
- session_loss::SessionLossWatch (POS: whether the server forgot the session, fed by the streamable-HTTP responses)
- session_actor::MCPSessionActor (POS: MCP persistent-session layer; the actor whose auth provider, auth state and session watch the transport is wired to)

[OUTPUT]
- build_actor_http_target: the SSE or streamable-HTTP transport context manager of a connection dict, wired to the
  actor's auth provider, auth state and (streamable HTTP only) session watch

[POS]
Internal support module for ``session_actor_tools.py``. Both transports are built here so that every HTTP request of a
session carries the provider's current credentials and every response reaches the auth state, whichever transport
carries them; a streamable-HTTP response also reaches the session watch, because only that transport has a session id.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx2
    from mcp.client._transport import TransportStreams
    from mcp.shared._httpx_utils import McpHttpClientFactory

    from .session_actor import MCPSessionActor


def _observing(
    factory: McpHttpClientFactory, hook: Callable[[httpx2.Response], Awaitable[None]]
) -> McpHttpClientFactory:
    """Wrap an SSE client factory so every client it builds reports its responses to *hook*."""

    def build(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        client = factory(headers=headers, timeout=timeout, auth=auth)
        client.event_hooks["response"].append(hook)
        return client

    return build


def build_actor_http_target(
    actor: MCPSessionActor, conn: dict[str, object]
) -> AbstractAsyncContextManager[TransportStreams]:
    """Build the transport of an SSE or streamable-HTTP server from its connection dict.

    The connection dict's headers are the static ones; the actor's auth provider supplies the credentials per request.
    """
    from .auth_flow import ProviderAuth
    from .client import MCPClientManager

    url = conn.get("url")
    if not url:
        raise ValueError(f"MCP server '{actor.server_name}': HTTP transport requires 'url'")
    url_str = str(url)
    raw_headers = conn.get("headers")
    headers: dict[str, str] = dict(raw_headers) if isinstance(raw_headers, dict) else {}
    provider = actor._auth_provider
    auth = ProviderAuth(provider, actor.server_name, url_str) if provider is not None else None
    ssl_ctx = (
        MCPClientManager._build_ssl_context_from_dict(actor.server_name, conn)
        if MCPClientManager.has_custom_tls(conn)
        else None
    )
    if conn.get("transport") == "sse":
        from mcp.client.sse import sse_client

        sse_factory = MCPClientManager.build_sse_client_factory(url_str, ssl_context=ssl_ctx)
        return sse_client(
            url_str,
            headers=headers or None,
            httpx_client_factory=_observing(sse_factory, actor.auth_state.on_response),
            auth=auth,
        )
    from mcp.client.streamable_http import streamable_http_client

    http_client = MCPClientManager.build_streamable_http_client(headers, url=url_str, ssl_context=ssl_ctx)
    if auth is not None:
        http_client.auth = auth
    http_client.event_hooks["response"].append(actor.auth_state.on_response)
    http_client.event_hooks["response"].append(actor._session_watch.on_response)
    actor._http_client = http_client
    return streamable_http_client(url_str, http_client=http_client)
