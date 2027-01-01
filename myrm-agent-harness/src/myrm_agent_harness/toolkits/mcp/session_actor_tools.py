"""Tool binding, runtime security posture enforcement, dynamic refresh, and proxy creation for MCPSessionActor.

[INPUT]
- config::mcp_tool_name, mcp_tool_prefix (POS: MCP Configuration — server prefix and the model-visible tool name)
- config_scan::scan_mcp_runtime_surface (POS: static/runtime MCP scanners)
- errors::MCPRuntimePostureError (POS: MCP error handling utilities)
- session_actor_processing::process_actor_tools (POS: the actor's tool post-processing, shared by start and refresh)
- session_actor_http::build_actor_http_target (POS: the SSE / streamable-HTTP transports, wired to the actor's auth provider, auth state and session watch)
- session_loss::settle_call_failure, settle_read_failure (POS: fail a queued call or read and say whether the server forgot the session)
- tool_converter::convert_mcp_tools (POS: MCP→LangChain tool converter)
- tool_listing::list_all_mcp_tools (POS: the whole tools/list catalogue of one server, all pages)
- structured_tool::SafeStructuredTool (POS: MCP/OpenAPI tool construction; the class of the proxy tools)
- session_actor::MCPSessionActor (POS: MCP persistent-session layer; the actor these functions act for)
- session_actor_types::_ToolCall, _ResourceRead, _ServeOutcome and the queue signals (POS: Internal support module for ``session_actor.py``; what the call queue carries and how serving it ends)
- security::check_osv_malware (POS: MCP security primitives; the OSV malware advisory check before a stdio spawn)
- transport::get_workspace_trust_gate (POS: Executor-backed MCP Stdio Transport; the workspace trust gate)
- env_guard::sanitize_mcp_env (POS: MCP stdio security guard layer; environment variable sanitization)

[OUTPUT]
- enforce_actor_runtime_posture: fail-closed runtime posture scanner
- refresh_actor_tools: dynamic execution-layer tool refresh for notifications/tools/list_changed (model-visible proxy tools stay frozen)
- resolve_actor_tool: tool lookup with dash/underscore and prefix normalization
- make_actor_proxy_tool: builds schema-identical SafeStructuredTool with transparent cross-TTL rebinding
- check_actor_stdio_security_gates: enforces WorkspaceTrustGate and OSV malware checks before stdio spawn
- build_actor_client_target: builds transport context manager (stdio / sse / streamable_http with TLS & SSRF guard)
- serve_actor_queue: serves queued calls one at a time on the warm session; a caller that gives up cancels its in-flight request, and a call the server refused for its session rebuilds the session

[POS]
Internal support module for ``session_actor.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool

from .config import mcp_tool_name, mcp_tool_prefix
from .session_actor_processing import process_actor_tools
from .session_loss import settle_call_failure, settle_read_failure
from .structured_tool import SafeStructuredTool

if TYPE_CHECKING:
    from mcp.client._transport import TransportStreams

    from .session_actor import MCPSessionActor
    from .session_actor_types import _ToolCall

logger = logging.getLogger(__name__)


def enforce_actor_runtime_posture(
    actor: MCPSessionActor,
    instructions: str | None,
    processed: list[BaseTool],
) -> None:
    """Fail closed when MCP instructions, tool names, or tool descriptions are high/critical risk."""
    from .config_scan import (
        MCPRuntimeToolSurface,
        format_mcp_scan_block_message,
        scan_mcp_runtime_surface,
    )
    from .errors import MCPRuntimePostureError

    surfaces = tuple(
        MCPRuntimeToolSurface(
            name=str(tool.name),
            description=str(getattr(tool, "description", "") or ""),
        )
        for tool in processed
    )
    result = scan_mcp_runtime_surface(
        actor.server_name,
        instructions=instructions,
        tools=surfaces,
    )
    if not result.allow_use:
        actor._security_terminated = True
        raise MCPRuntimePostureError(
            format_mcp_scan_block_message(result),
            server_name=actor.server_name,
        )


async def refresh_actor_tools(actor: MCPSessionActor, session: object) -> None:
    """Re-fetch tools from the server after a ``list_changed`` notification.

    Runs inside the owner task (serialised by the queue), so no locks are
    needed. Updates ``actor._tools`` (execution layer) but leaves
    ``actor._proxy_tools`` frozen (prompt prefix cache stability).
    """
    from .tool_converter import convert_mcp_tools
    from .tool_listing import list_all_mcp_tools

    try:
        old_names = set(actor._tools)
        async with asyncio.timeout(actor._connect_timeout):
            raw_tools = convert_mcp_tools(
                await list_all_mcp_tools(session, server_name=actor.server_name),  # type: ignore[arg-type]
                session.call_tool,  # type: ignore[attr-defined]
                server_name=actor.server_name,
            )
        processed = process_actor_tools(actor, raw_tools)
        new_names = {tool.name for tool in processed}
        added = new_names - old_names
        if added:
            added_tools = [tool for tool in processed if tool.name in added]
            try:
                actor._enforce_runtime_posture(None, added_tools)
            except Exception as exc:
                from .errors import MCPRuntimePostureError

                if isinstance(exc, MCPRuntimePostureError):
                    logger.warning(
                        "MCP server '%s': runtime posture blocked dynamic tool refresh: %s",
                        actor.server_name,
                        exc,
                    )
                    return
                raise
        actor._tools = {tool.name: tool for tool in processed}
        removed = old_names - new_names
        if added or removed:
            parts: list[str] = []
            if added:
                parts.append(f"added: {', '.join(sorted(added))}")
            if removed:
                parts.append(f"removed: {', '.join(sorted(removed))}")
            logger.warning(
                "MCP server '%s': tools changed dynamically — %s",
                actor.server_name,
                "; ".join(parts),
            )
        else:
            logger.info(
                "MCP server '%s': dynamic refresh — %d tool(s), no changes",
                actor.server_name,
                len(actor._tools),
            )
    except Exception:
        logger.warning(
            "MCP server '%s': dynamic tool refresh failed",
            actor.server_name,
            exc_info=True,
        )


def resolve_actor_tool(actor: MCPSessionActor, tool_name: str) -> BaseTool | None:
    """Resolve a tool by exact name, dash/underscore variant, or prefixed name."""
    tool = actor._tools.get(tool_name)
    if tool is not None:
        return tool
    for variant in (tool_name.replace("-", "_"), tool_name.replace("_", "-")):
        tool = actor._tools.get(variant)
        if tool is not None:
            return tool
    if not tool_name.startswith(mcp_tool_prefix(actor.server_name)):
        return actor._tools.get(mcp_tool_name(actor.server_name, tool_name))
    return None


def make_actor_proxy_tool(actor: MCPSessionActor, real_tool: BaseTool) -> SafeStructuredTool:
    """Build a schema-identical proxy that routes execution through the actor queue.

    When the original actor has been closed after idle TTL eviction (or exhausted
    its in-place reconnect budget) and was not terminated due to a security
    violation, ``_actor_resolver`` transparently re-acquires a fresh warm actor
    from the connection pool without mutating the bound ``SafeStructuredTool``
    instance or invalidating the LLM prompt cache.
    """
    tool_name = real_tool.name
    current_actor = actor

    async def _proxy(**params: object) -> object:
        nonlocal current_actor
        if not current_actor.is_healthy() and not current_actor._security_terminated:
            resolver = current_actor._actor_resolver
            if resolver is not None:
                rebound = await resolver()
                if rebound is not None and rebound.is_healthy():
                    current_actor = rebound
        return await current_actor.call(tool_name, params)

    return SafeStructuredTool(
        name=tool_name,
        description=real_tool.description,
        args_schema=real_tool.args_schema or {"type": "object", "properties": {}},
        coroutine=_proxy,
        response_format="content",
        metadata=real_tool.metadata,
    )


async def check_actor_stdio_security_gates(actor: MCPSessionActor, conn: dict[str, object]) -> None:
    """Enforce WorkspaceTrustGate and OSV malware checks before spawning stdio MCP servers."""
    if str(conn.get("transport", "stdio")) != "stdio":
        return
    from .security import check_osv_malware
    from .transport import get_workspace_trust_gate

    raw_cwd = conn.get("cwd")
    cwd_val = str(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd else None
    raw_plugin_root = conn.get("plugin_root")
    plugin_root_val = str(raw_plugin_root) if isinstance(raw_plugin_root, str) and raw_plugin_root else None

    gate = get_workspace_trust_gate()
    if gate is not None:
        try:
            gate.assert_mcp_spawn_allowed(
                workspace_root=None,
                cwd=cwd_val,
                plugin_root=plugin_root_val,
                trust_level=gate.get_trust_level(),
            )
        except Exception:
            actor._security_terminated = True
            raise

    raw_cmd = conn.get("command")
    raw_args = conn.get("args")
    if isinstance(raw_cmd, str) and raw_cmd:
        advisory = await check_osv_malware(
            raw_cmd,
            [str(a) for a in raw_args] if isinstance(raw_args, list) else None,
            use_cache=True,
        )
        if advisory:
            actor._security_terminated = True
            raise RuntimeError(
                f"MCP security check failed for '{actor.server_name}': Malware advisory detected: {advisory}"
            )


def build_actor_client_target(
    actor: MCPSessionActor, conn: dict[str, object]
) -> AbstractAsyncContextManager[TransportStreams]:
    """Build the transport target for ``mcp.ClientSession`` from the connection config dict."""
    if conn.get("transport", "stdio") in ("sse", "streamable_http"):
        from .session_actor_http import build_actor_http_target

        return build_actor_http_target(actor, conn)

    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client

    from .env_guard import sanitize_mcp_env

    raw_command = conn.get("command")
    raw_args = conn.get("args")
    args_list = raw_args if isinstance(raw_args, list) else []
    env = conn.get("env")
    cwd = conn.get("cwd")

    sanitized_env: dict[str, str] | None = None
    if isinstance(env, dict):
        clean_env, _ = sanitize_mcp_env({str(k): str(v) for k, v in env.items() if v is not None})
        sanitized_env = clean_env if clean_env else None

    return stdio_client(
        StdioServerParameters(
            command=str(raw_command),
            args=[str(a) for a in args_list],
            env=sanitized_env,
            cwd=str(cwd) if cwd else None,
        )
    )


_CALLER_GONE = object()


async def _invoke_for_caller(actor: MCPSessionActor, call: _ToolCall) -> object:
    """Run one call as its own task so a caller that gives up cancels the request that is in flight.

    Awaited inline, a cancelled caller would leave the actor busy until the remote call ended and the server would keep
    working on a result nobody wants. As a task, the caller's cancellation reaches the MCP SDK, which sends
    ``notifications/cancelled`` and frees the session for the next call. Cancelling the owner task itself still
    propagates, so shutdown behaves as before. The task runs in a copy of the caller's context, not in the owner's,
    which belongs to whoever started the session. Returns ``_CALLER_GONE`` when the caller left.
    """

    def _cancel_when_caller_leaves(future: asyncio.Future[object]) -> None:
        if future.cancelled():
            worker.cancel()

    worker = asyncio.create_task(actor._invoke(call.tool_name, call.params), context=call.caller.copy())
    call.future.add_done_callback(_cancel_when_caller_leaves)
    try:
        await asyncio.wait({worker})
    except asyncio.CancelledError:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await worker
        raise
    if worker.cancelled():
        if call.future.cancelled():
            return _CALLER_GONE
        raise asyncio.CancelledError
    return worker.result()


async def serve_actor_queue(actor: MCPSessionActor, session: object) -> object:
    """Serve queued calls on ``session`` until shutdown or a transport break.

    One call runs at a time on purpose: the host cannot know how many requests a server handles at once, and the
    outer time bound of a script's call (``call_backstop``) counts the wait in this queue. Letting calls overlap on
    one session first needs a way to tell a busy actor from a wedged one, and a decision on how result-cache writes
    are ordered against cache clearing.
    """
    from .session_actor_types import (
        _RECONNECT_SIGNAL,
        _REFRESH_SIGNAL,
        _SHUTDOWN,
        _ResourceRead,
        _ServeOutcome,
        _ToolCall,
    )

    get_task: asyncio.Task[_ToolCall | object] | None = None
    try:
        while True:
            if get_task is None:
                get_task = asyncio.ensure_future(actor._queue.get())
            if actor._keepalive_interval > 0:
                done, _pending = await asyncio.wait({get_task}, timeout=actor._keepalive_interval)
                if not done:
                    if await actor._keepalive_ok(session):
                        continue
                    return _ServeOutcome.RECONNECT
                item = get_task.result()
            else:
                item = await get_task
            get_task = None

            if item is _SHUTDOWN:
                return _ServeOutcome.SHUTDOWN
            if item is _RECONNECT_SIGNAL:
                return _ServeOutcome.RECONNECT
            if item is _REFRESH_SIGNAL:
                await actor._refresh_tools(session)
                continue
            if isinstance(item, _ResourceRead):
                if item.future.cancelled():
                    continue
                try:
                    resource_bytes = await actor._read_resource(session, item.uri)
                    if not item.future.done():
                        item.future.set_result(resource_bytes)
                except asyncio.CancelledError:
                    if not item.future.done():
                        item.future.set_exception(
                            RuntimeError(f"MCP session '{actor.server_name}' closed during resource read")
                        )
                    raise
                except (ConnectionError, ProcessLookupError, EOFError, BrokenPipeError) as exc:
                    if not item.future.done():
                        item.future.set_exception(exc)
                    logger.warning(
                        "MCP session '%s' transport broke during resource read; reconnecting: %s",
                        actor.server_name,
                        exc,
                    )
                    return _ServeOutcome.RECONNECT
                except Exception as exc:
                    if settle_read_failure(item, exc, actor._session_watch):
                        return _ServeOutcome.RECONNECT
                continue
            if not isinstance(item, _ToolCall) or item.future.cancelled():
                continue
            try:
                result = await _invoke_for_caller(actor, item)
                if result is _CALLER_GONE:
                    continue
                if not item.future.done():
                    item.future.set_result(result)
            except asyncio.CancelledError:
                if not item.future.done():
                    item.future.set_exception(RuntimeError(f"MCP session '{actor.server_name}' closed during call"))
                raise
            except (ConnectionError, ProcessLookupError, EOFError, BrokenPipeError) as exc:
                if not item.future.done():
                    item.future.set_exception(exc)
                logger.warning(
                    "MCP session '%s' transport broke during call; reconnecting: %s",
                    actor.server_name,
                    exc,
                )
                return _ServeOutcome.RECONNECT
            except Exception as exc:
                if settle_call_failure(item, exc, actor._session_watch):
                    return _ServeOutcome.RECONNECT
    finally:
        if get_task is not None and not get_task.done():
            get_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await get_task
        elif get_task is not None and not get_task.cancelled():
            with contextlib.suppress(Exception):
                actor._queue.put_nowait(get_task.result())
