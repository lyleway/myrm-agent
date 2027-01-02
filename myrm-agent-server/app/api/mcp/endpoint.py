"""MCP server endpoint for external agent memory access.

[INPUT]
- myrm_agent_harness.toolkits.memory.agent_surface.mcp_server::MemoryMCPServer (POS: MCP server adapter that lets external AI agents access the memory system via standard MCP protocol)
- myrm_agent_harness.toolkits.wiki.mcp_server::register_wiki_mcp_tools (POS: MCP adapter exposing wiki knowledge base tools to external agents)
- app.services.connect::get_connect_service (POS: Token verification)
- app.services.external_agents.memory_grants::get_memory_grants (POS: The memory credentials of delegated external agents) [lazy]
- app.api.mcp.delegation_scope::read_only_request, readable_only, require_readable (POS: The write guard of a delegated agent's credential)
- app.api.mcp.desktop_scope::desktop_session_for_agent, is_desktop_control_enabled_for_agent, set_request_desktop_enabled (POS: Desktop control tools on the endpoint)
- app.api.mcp.wiki_scope::wiki_boundary_enabled_for_agent, wiki_tools_for_agent (POS: Wiki on the endpoint: the profile's flag and its tool bundle)
- app.core.memory.adapters.setup::create_memory_manager, resolve_context_binding (POS: MemoryManager factory)

[OUTPUT]
- setup_mcp_endpoint: mount the lazy /mcp endpoint on FastAPI app
- shutdown_mcp_endpoint: cancel session manager task group

[POS]
Exposes the memory system and wiki knowledge base as a stateless Streamable HTTP
MCP endpoint that external agents (Claude Code, Cursor, etc.) can connect to.
Each Bearer token carries an agent_id: a Connect token (an external client the user connected, full tool set) or a
delegation credential (an external agent Myrm itself delegated to, which only reads: its listing and its calls are
held to the read-only tools). Middleware dynamically binds the
MemoryManager and the wiki tool bundle to the target Agent Profile + SharedContext
via ContextVar, and sets wiki boundary rejection for memory_store when the agent
profile enables wiki. Wiki tools are visible only when the profile enables wiki;
wiki_ingest on this surface accepts URLs and raw text only (local file paths are
refused). Mounted at /mcp on the FastAPI application during startup; the MCP
server stack loads on the first authorized request.

Stateless mode (no Mcp-Session-Id tracking) is used because all four memory
tools are inherently per-request — auth and agent scoping are handled
entirely by the Bearer token middleware, not by MCP session state.

FastAPI's mount() does not propagate lifespan events to sub-apps, so the
session manager's task group runs in a background task cancelled on shutdown.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.mcp.delegation_scope import read_only_request, readable_only, require_readable
from app.api.mcp.desktop_scope import (
    clear_mcp_desktop_sessions,
    desktop_session_for_agent,
    get_request_desktop_enabled,
    is_desktop_control_enabled_for_agent,
    reset_request_desktop_enabled,
    set_request_desktop_enabled,
)
from app.api.mcp.wiki_scope import wiki_boundary_enabled_for_agent, wiki_tools_for_agent

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import FastAPI
    from mcp.server.mcpserver import Context
    from mcp.types import CallToolResult, InputRequiredResult, Tool
    from myrm_agent_harness.toolkits.memory.manager import MemoryManager

logger = logging.getLogger(__name__)

_session_manager_task: asyncio.Task[None] | None = None
_session_manager_ready = asyncio.Event()
_lazy_mcp_app: ASGIApp | None = None
_lazy_init_lock: asyncio.Lock | None = None
_lazy_init_lock_loop: asyncio.AbstractEventLoop | None = None
_lazy_mcp_loop: asyncio.AbstractEventLoop | None = None


async def _memory_manager_for_agent(agent_id: str) -> MemoryManager:
    from app.core.memory.adapters.setup import (
        create_memory_manager,
        resolve_context_binding,
    )
    from app.services.agent.platform_config import load_platform_embedding_config
    from app.services.memory.shared_context.shared_context import (
        resolve_shared_context_ids,
    )

    shared_context_ids = await resolve_shared_context_ids(agent_id=agent_id)
    binding = resolve_context_binding(
        namespaces=None,
        agent_id=agent_id,
        channel_id=None,
        conversation_id=None,
        task_id=None,
        shared_context_ids=shared_context_ids,
    )
    embedding_cfg = await load_platform_embedding_config()
    return await create_memory_manager(
        binding,
        embedding_cfg,
        approval_required=False,
    )


async def _pending_mcp_app(scope: Scope, receive: Receive, send: Send) -> None:
    raise RuntimeError("MCP app must be resolved before it is served")


class _MCPTokenAuthMiddleware:
    """ASGI middleware validating Bearer tokens for MCP requests.

    A Connect token opens the whole endpoint to the client the user connected. A delegation credential opens the
    memory of the agent it was issued for, read only, to the external agent Myrm delegated a turn to.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        resolve_app: Callable[[], Awaitable[ASGIApp]] | None = None,
    ) -> None:
        self.app = app
        self._resolve_app = resolve_app

    async def _target_app(self) -> ASGIApp:
        if self._resolve_app is not None:
            return await self._resolve_app()
        return self.app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if self._resolve_app is not None:
                # Never build the lazy MCP backend for an unauthenticated non-HTTP scope.
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        auth_header = request.headers.get("authorization", "")

        if not auth_header.startswith("Bearer "):
            response = JSONResponse(
                {"error": "Missing or invalid Authorization header"},
                status_code=401,
            )
            await response(scope, receive, send)
            return

        token = auth_header[7:]
        from app.services.connect import get_connect_service
        from app.services.external_agents.memory_grants import get_memory_grants

        grant = get_memory_grants().resolve(token)
        if grant is not None:
            await self._serve(
                scope,
                receive,
                send,
                label=f"delegation:{grant.external_agent}",
                agent_id=grant.agent_id,
                read_only=True,
            )
            return

        service = get_connect_service()
        resolved = service.resolve_token(token)
        if resolved is None:
            response = JSONResponse(
                {"error": "Invalid or revoked token"},
                status_code=403,
            )
            await response(scope, receive, send)
            return

        await self._serve(
            scope,
            receive,
            send,
            label=resolved.profile_id,
            agent_id=resolved.agent_id,
            expose_desktop=getattr(resolved, "expose_desktop", False),
            on_ready=lambda: service.mark_ready(resolved.profile_id),
        )

    async def _serve(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        label: str,
        agent_id: str,
        read_only: bool = False,
        expose_desktop: bool = False,
        on_ready: Callable[[], None] | None = None,
    ) -> None:
        """Run the MCP app with the memory, wiki and desktop scope of ``agent_id`` bound to this request."""
        try:
            mcp_app = await self._target_app()
        except Exception:
            logger.exception(
                "MCP backend initialization failed for profile=%s agent=%s",
                label,
                agent_id,
            )
            await JSONResponse({"error": "Memory scope unavailable"}, status_code=503)(scope, receive, send)
            return

        from myrm_agent_harness.toolkits.memory.agent_surface.mcp_server import (
            reset_request_memory_manager,
            reset_request_wiki_boundary_enabled,
            set_request_memory_manager,
            set_request_wiki_boundary_enabled,
        )
        from myrm_agent_harness.toolkits.wiki.mcp_server import (
            reset_request_wiki_tools,
            set_request_wiki_tools,
        )

        scope["state"] = scope.get("state", {})
        scope["state"]["mcp_profile_id"] = label
        scope["state"]["mcp_agent_id"] = agent_id

        ctx_token = None
        wiki_token = None
        wiki_tools_token = None
        desktop_token = None
        desktop_enabled_token = None
        try:
            try:
                manager = await _memory_manager_for_agent(agent_id)
                ctx_token = set_request_memory_manager(manager)
                wiki_enabled = await wiki_boundary_enabled_for_agent(agent_id)
                wiki_token = set_request_wiki_boundary_enabled(wiki_enabled)
                wiki_tools_token = set_request_wiki_tools(
                    await wiki_tools_for_agent(agent_id, wiki_enabled=wiki_enabled, read_only=read_only)
                )

                from myrm_agent_harness.toolkits.computer_use.mcp_server import (
                    reset_request_desktop_session,
                    set_request_desktop_session,
                )

                desktop_eligible = await is_desktop_control_enabled_for_agent(agent_id)
                allow_desktop = desktop_eligible and expose_desktop
                desktop_enabled_token = set_request_desktop_enabled(allow_desktop)
                if allow_desktop:
                    desktop_session = desktop_session_for_agent(agent_id)
                    desktop_token = set_request_desktop_session(desktop_session)

                if on_ready is not None:
                    on_ready()
            except Exception:
                logger.exception(
                    "MCP scope resolution failed for profile=%s agent=%s",
                    label,
                    agent_id,
                )
                await JSONResponse({"error": "Memory scope unavailable"}, status_code=503)(scope, receive, send)
                return

            with read_only_request(read_only):
                await mcp_app(scope, receive, send)
        finally:
            if desktop_token is not None:
                from myrm_agent_harness.toolkits.computer_use.mcp_server import reset_request_desktop_session

                reset_request_desktop_session(desktop_token)
            if desktop_enabled_token is not None:
                reset_request_desktop_enabled(desktop_enabled_token)
            if wiki_tools_token is not None:
                reset_request_wiki_tools(wiki_tools_token)
            if wiki_token is not None:
                reset_request_wiki_boundary_enabled(wiki_token)
            if ctx_token is not None:
                reset_request_memory_manager(ctx_token)


async def _stop_session_manager() -> None:
    global _session_manager_task, _session_manager_ready
    task = _session_manager_task
    _session_manager_task = None
    if task is not None:
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if task.get_loop() is current_loop:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        elif not task.done():
            try:
                task.cancel()
            except RuntimeError:
                pass
        logger.info("MCP session manager stopped")
    _session_manager_ready = asyncio.Event()


async def _build_mcp_asgi_app() -> ASGIApp:
    global _session_manager_ready, _session_manager_task

    from mcp.server.transport_security import TransportSecuritySettings
    from myrm_agent_harness.toolkits.computer_use.mcp_server import (
        get_request_desktop_session,
        register_desktop_mcp_tools,
    )
    from myrm_agent_harness.toolkits.memory.agent_surface.mcp_server import MemoryMCPServer
    from myrm_agent_harness.toolkits.wiki.mcp_server import (
        get_request_wiki_tools,
        register_wiki_mcp_tools,
    )

    mcp_server = MemoryMCPServer(approval_required=False, stateless_http=True)
    register_desktop_mcp_tools(mcp_server.mcp, get_request_desktop_session)
    register_wiki_mcp_tools(mcp_server.mcp, get_request_wiki_tools)

    orig_list_tools = mcp_server.mcp.list_tools
    orig_call_tool = mcp_server.mcp.call_tool

    async def _filtered_list_tools() -> list[Tool]:
        tools = await orig_list_tools()
        if not get_request_desktop_enabled():
            tools = [t for t in tools if not getattr(t, "name", "").startswith("desktop_")]
        if get_request_wiki_tools() is None:
            tools = [t for t in tools if not getattr(t, "name", "").startswith("wiki_")]
        return readable_only(tools)

    async def _guarded_call_tool(
        name: str,
        arguments: dict[str, object],
        context: Context[object, object] | None = None,
    ) -> CallToolResult | InputRequiredResult:
        # A client can call a tool it was never listed, so hiding it from the listing is not the guard.
        require_readable(name)
        return await orig_call_tool(name, arguments, context)

    # setattr, not assignment: mypy rejects assigning to a method and pyright flags the ignore that silences it.
    for attribute, override in (("list_tools", _filtered_list_tools), ("call_tool", _guarded_call_tool)):
        setattr(mcp_server.mcp, attribute, override)
    mcp_asgi_app = mcp_server.get_streamable_http_app(
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(
            # Loopback names with any port: the SDK matches ``name:*`` only against a Host that carries a port.
            allowed_hosts=[
                "localhost:*",
                "127.0.0.1:*",
            ]
        ),
    )

    sm = mcp_server.mcp.session_manager
    if sm is not None:

        async def _run_session_manager() -> None:
            async with sm.run():
                _session_manager_ready.set()
                await asyncio.Event().wait()

        _session_manager_ready = asyncio.Event()
        _session_manager_task = asyncio.create_task(_run_session_manager())
        await asyncio.wait_for(_session_manager_ready.wait(), timeout=5.0)

    return mcp_asgi_app


async def ensure_mcp_app_ready() -> ASGIApp:
    """Build the MCP ASGI app once per event loop, under a lock shared by concurrent first requests."""
    global _lazy_mcp_app, _lazy_init_lock, _lazy_init_lock_loop, _lazy_mcp_loop
    current_loop = asyncio.get_running_loop()
    if _lazy_mcp_app is not None:
        task_alive = _session_manager_task is None or not _session_manager_task.done()
        if _lazy_mcp_loop is current_loop and task_alive:
            return _lazy_mcp_app
        _lazy_mcp_app = None
        _lazy_init_lock = None
        _lazy_init_lock_loop = None
        _lazy_mcp_loop = None
        if _session_manager_task is not None and _session_manager_task.get_loop() is current_loop:
            await _stop_session_manager()
    if _lazy_init_lock is None or _lazy_init_lock_loop is not current_loop:
        _lazy_init_lock = asyncio.Lock()
        _lazy_init_lock_loop = current_loop
    async with _lazy_init_lock:
        if _lazy_mcp_app is not None and _lazy_mcp_loop is current_loop:
            return _lazy_mcp_app
        try:
            app = await _build_mcp_asgi_app()
        except Exception:
            await _stop_session_manager()
            raise
        _lazy_mcp_app = app
        _lazy_mcp_loop = current_loop
        return app


async def setup_mcp_endpoint(app: FastAPI) -> None:
    """Mount the lazy MCP memory endpoint at /mcp.

    Mounting imports no MCP SDK code; the server stack is built on the first authorized request.
    """
    global _lazy_mcp_app, _lazy_init_lock, _lazy_init_lock_loop, _lazy_mcp_loop

    if _session_manager_task is not None:
        await _stop_session_manager()
    _lazy_mcp_app = None
    _lazy_init_lock = None
    _lazy_init_lock_loop = None
    _lazy_mcp_loop = None

    try:
        from app.api.mcp.origin_guard import _MCPOriginGuardMiddleware, resolve_origin_guard
        from app.config.settings import settings

        authed_app = _MCPTokenAuthMiddleware(_pending_mcp_app, resolve_app=ensure_mcp_app_ready)
        origin_guard = resolve_origin_guard(host=getattr(settings, "host", "127.0.0.1"))
        guarded_app = _MCPOriginGuardMiddleware(authed_app, guard=origin_guard)
        app.mount("/mcp", guarded_app)
        logger.info("MCP memory endpoint mounted at /mcp (DNS-rebinding protected)")
    except Exception as e:
        logger.warning("MCP endpoint not mounted: %s", e)


async def shutdown_mcp_endpoint() -> None:
    """Cancel the MCP session manager background task and drop the lazy server state."""
    global _lazy_mcp_app, _lazy_init_lock, _lazy_init_lock_loop, _lazy_mcp_loop
    clear_mcp_desktop_sessions()
    await _stop_session_manager()
    _lazy_mcp_app = None
    _lazy_init_lock = None
    _lazy_init_lock_loop = None
    _lazy_mcp_loop = None
