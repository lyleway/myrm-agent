"""MCP tool post-processing — pure functions over LangChain tool objects.

Sibling of ``agent.py``: keeps ``MCPAgent`` as the orchestration facade while
the per-tool pipeline stages (filtering, description limits, schema
sanitization, safety annotations, name prefixing) live here as stateless
module-level functions.

[INPUT]
- config::mcp_tool_name, mcp_tool_prefix, should_register_mcp_tool (POS: MCP configuration, the model-visible tool name, and per-server tool filter function)
- errors::MCPToolFailure (POS: MCP-specific error types; the marked ``str`` a failed call is rendered as)
- schema::FlattenMeta, canonicalize_schema_for_cache, flatten_deep_schema, flatten_json_schema, has_dot_keys, nest_flat_arguments, coerce_arguments_by_schema, prepare_mcp_call_arguments (POS: MCP inbound tool schema normalization)
- annotations::judge, recorded_annotations (POS: the only place a server's self-reported hints turn into host behavior)
- call_scope::current_oversized_handler (POS: the handler the caller of the call being served asked for)
- core.security.tool_registry::register_ptc_safety_metadata, evict_ptc_safety_metadata_by_prefix (POS: Tool metadata and permission mapping)

[OUTPUT]
- apply_tool_filter, enforce_description_limits, sanitize_tools, register_tool_annotations, evict_tool_annotations, prefix_tool_names
- wrap_tools_with_timeout (timeout, result normalization, output-size guard; failures it renders as text are ``MCPToolFailure``)

[POS]
MCP tool post-processing. Applies config-time least-privilege filtering, caps
overlong descriptions for token economy, sanitizes argument schemas
($ref→canonicalize→flatten→coerce→nest), records each tool's safety metadata in
the PTC safety registry (judged from the server's declared hints), renames
each tool ``mcp__{server}__{tool}`` for collision and permission-bypass
isolation within the 64-character name budget (``tool_name``),
and wraps execution with timeout, result normalization, content boundary
defense, and oversized-output guarding. No agent/runtime coupling — invoked by
``MCPAgent.process_session_tools``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, cast

from langchain_core.tools import BaseTool

from myrm_agent_harness.core.security.tool_registry import (
    evict_ptc_safety_metadata_by_prefix,
    register_ptc_safety_metadata,
)

from .annotations import judge, recorded_annotations
from .call_scope import current_oversized_handler
from .config import (
    mcp_tool_name,
    mcp_tool_prefix,
    should_register_mcp_tool,
)
from .errors import MCPToolFailure
from .result_processing import (
    emit_mcp_app_event,
    handle_oversized_output,
    normalize_mcp_result,
    truncate_multimodal_text_blocks,
    wrap_multimodal_text_blocks,
)
from .schema import (
    FlattenMeta,
    canonicalize_schema_for_cache,
    coerce_arguments_by_schema,
    flatten_deep_schema,
    flatten_json_schema,
    has_dot_keys,
    nest_flat_arguments,
    prepare_mcp_call_arguments,
)
from .schema.key_sanitize import restore_property_keys, sanitize_property_keys

logger = logging.getLogger(__name__)

# Auto-generated MCP servers (e.g. Swagger/OpenAPI converters) may embed
# 15-60 KB of API docs into tool descriptions, wasting massive tokens.
# 2048 chars ≈ 512 tokens — sufficient for core descriptions while
# capping 50 tools at ~25K tokens (vs. 750K+ without truncation).
_MAX_MCP_TOOL_DESCRIPTION_LEN = 2048


def apply_tool_filter(
    tools: Sequence[BaseTool],
    server_name: str,
    tool_include: list[str] | None,
    tool_exclude: list[str] | None,
) -> list[BaseTool]:
    """Apply the per-server include/exclude whitelist to fetched tools.

    Runs at the single tool-fetch entry point so both direct and PTC-skill
    paths share identical filtering — filtered-out tools never reach the LLM,
    the permission engine, or PTC skill generation (config-time least privilege).
    """
    if not tool_include and not tool_exclude:
        return list(tools)
    filtered = [t for t in tools if should_register_mcp_tool(t.name, tool_include, tool_exclude)]
    removed = len(tools) - len(filtered)
    if removed:
        logger.info(
            "MCP server '%s': tool filter kept %d/%d tools (%d removed by include/exclude)",
            server_name,
            len(filtered),
            len(tools),
            removed,
        )
    return filtered


def enforce_description_limits(tools: list[BaseTool]) -> None:
    """Truncate overlong MCP tool descriptions to prevent token waste."""
    limit = _MAX_MCP_TOOL_DESCRIPTION_LEN
    for tool in tools:
        desc = getattr(tool, "description", None) or ""
        if len(desc) > limit:
            logger.warning(
                "MCP tool '%s' description truncated from %d to %d chars",
                getattr(tool, "name", "?"),
                len(desc),
                limit,
            )
            tool.description = desc[:limit] + "..."


def sanitize_tools(tools: list[BaseTool]) -> None:
    """Sanitize tool schemas: $ref resolution -> canonicalize -> key sanitize -> deep-flatten -> coerce -> nest.

    Full error-tolerance chain for MCP tool parameters:
    1. Resolve $ref pointers inline
    2. Canonicalize key ordering for prompt prefix cache stability
    3. Rename non-conforming property keys (provider key-pattern compat);
       the reverse map rides on ``tool.metadata`` so dispatch can restore
       the original wire names before the MCP call
    4. Flatten deeply-nested schemas to dot-path notation (for LLM compatibility)
    5. Wrap execution with type coercion + argument nesting restoration +
       wire-name restoration
    """
    for tool in tools:
        flatten_meta = FlattenMeta(was_flattened=False)
        # A tool may pass through ``sanitize_tools`` more than once (e.g. a
        # cached object re-processed by a later session). Once keys are
        # renamed the second pass finds nothing new, so fall back to the
        # restore map already stored on ``metadata`` — otherwise the fresh
        # wrapper would silently drop wire-name restoration.
        meta = getattr(tool, "metadata", {}) or {}
        restore_map = meta.get("_key_restore_map", {}) if isinstance(meta.get("_key_restore_map"), dict) else {}

        if hasattr(tool, "args_schema") and isinstance(tool.args_schema, dict):
            # Step 1: Resolve $ref pointers
            tool.args_schema = flatten_json_schema(tool.args_schema)
            # Step 2: Canonicalize key ordering for prefix cache stability
            tool.args_schema = canonicalize_schema_for_cache(tool.args_schema)  # type: ignore[assignment]
            # Step 3: Rename non-conforming property keys (runs before
            # flattening so the rename never interacts with the dot-path
            # separator used by ``nest_flat_arguments``).
            sanitized, new_renames = sanitize_property_keys(cast(dict[str, Any], tool.args_schema))
            if new_renames:
                restore_map = {**restore_map, **new_renames}
                meta = getattr(tool, "metadata", {}) or {}
                tool.metadata = {**meta, "_key_restore_map": restore_map}
            tool.args_schema = sanitized
            # Step 4: Flatten deep nesting to dot-path notation
            tool.args_schema, flatten_meta = flatten_deep_schema(tool.args_schema)

        # Step 5: Wrap execution with type coercion + argument nesting
        original_coroutine = getattr(tool, "coroutine", None)
        if original_coroutine:
            raw_schema = getattr(tool, "args_schema", None)
            schema_for_coercion = (
                raw_schema
                if isinstance(raw_schema, dict)
                else (
                    getattr(raw_schema, "model_json_schema", lambda: {})()
                    if raw_schema is not None and hasattr(raw_schema, "model_json_schema")
                    else {}
                )
            )

            async def _coercion_wrapper(
                *args: object,
                _orig: Callable[..., Awaitable[object]] = original_coroutine,
                _schema: dict[str, Any] = schema_for_coercion,
                _meta: FlattenMeta = flatten_meta,
                _restore: dict[str, str] = restore_map,
                **kwargs: object,
            ) -> object:
                coerced_kwargs = coerce_arguments_by_schema(_schema, kwargs)
                # Restore nested structure only if schema was flattened AND model used dot-keys
                if _meta.was_flattened and has_dot_keys(coerced_kwargs):
                    coerced_kwargs = nest_flat_arguments(coerced_kwargs)
                coerced_kwargs = prepare_mcp_call_arguments(coerced_kwargs, _schema)
                if _restore:
                    coerced_kwargs = restore_property_keys(coerced_kwargs, _restore)
                return await _orig(*args, **coerced_kwargs)

            tool.coroutine = _coercion_wrapper


def register_tool_annotations(tools: list[BaseTool], host_serial: bool = False) -> None:
    """Record each prefixed tool's safety metadata in the registry, judged from what its server declared."""
    for tool in tools:
        safety_meta, claims = judge(recorded_annotations(tool), host_serial=host_serial)
        register_ptc_safety_metadata(tool.name, safety_meta, claims)


def evict_tool_annotations(server_name: str) -> int:
    """Drop the registry records of every tool of one server and return how many were dropped."""
    return evict_ptc_safety_metadata_by_prefix(mcp_tool_prefix(server_name))


def prefix_tool_names(tools: list[BaseTool], server_name: str) -> None:
    """Rename each tool to ``mcp__{server}__{tool}`` (see ``mcp_tool_name``).

    Double-underscore delimiters eliminate the ambiguity that single
    underscores cause when server names contain underscores (e.g.
    ``mcp_a_b_tool`` could be server ``a`` + tool ``b_tool`` or
    server ``a_b`` + tool ``tool``).  With ``__`` the split is
    always unambiguous: ``mcp__{server}__{tool}``.

    Also prevents permission bypass when an MCP tool name
    coincidentally matches a built-in tool name. A name that would exceed
    the 64-character budget is shortened behind its prefix (see ``clamp_tool_name``).
    """
    for tool in tools:
        tool.name = mcp_tool_name(server_name, tool.name)


def wrap_tools_with_timeout(
    tools: list[BaseTool],
    timeout: float,
    max_output_chars: int = 100_000,
    credential_owner: str | None = None,
) -> None:
    """Wrap MCP tool execution with asyncio.timeout, normalize, and guard output size.

    When a tool result exceeds *max_output_chars* and the task that made the
    call set an ``oversized_handler_scope``, that handler is called first to
    persist the full content (e.g. into ArtifactVault), in the caller's own
    context.  If the handler returns a summary string it replaces the
    truncated output; without a handler, or if it returns ``None`` or raises,
    the existing head-truncation logic is used as fallback.  The wrapped tool
    holds no handler itself, so one pooled session serves every caller's own.

    Timeouts and unsupported content come back as ``MCPToolFailure`` text:
    identical to a plain string for the model, and recognizable to a script
    caller that needs an error rather than a result. A lost authorization is
    not decided here: the session knows from the transport's responses that
    its server refuses the credentials (``MCPAuthState.guard_call``). An app
    view a tool emits names *credential_owner*, the owner of the session's
    credentials, so its resource is read back through that session.
    """
    from myrm_agent_harness.core.security.detection.content_boundary import (
        wrap_untrusted,
    )
    from myrm_agent_harness.core.security.redact import redact_sensitive_text

    for tool in tools:
        original_coroutine = getattr(tool, "coroutine", None)
        if original_coroutine is None:
            continue

        tool_name = tool.name

        async def _timeout_wrapper(
            *args: object,
            _orig: Any = original_coroutine,
            _name: str = tool_name,
            _timeout: float = timeout,
            _max_chars: int = max_output_chars,
            _owner: str | None = credential_owner,
            **kwargs: object,
        ) -> str | list[dict[str, object]]:
            try:
                async with asyncio.timeout(_timeout):
                    raw = await _orig(*args, **kwargs)
                    normalized = normalize_mcp_result(raw)
                    if isinstance(normalized, str):
                        if len(normalized) > _max_chars:
                            normalized = handle_oversized_output(
                                normalized,
                                _name,
                                _max_chars,
                                current_oversized_handler(),
                            )
                        normalized = wrap_untrusted(normalized, source=f"mcp:{_name}")
                    else:
                        # Multimodal text blocks get the same output-size guard
                        # as plain-string results first, then the content
                        # boundary — a malicious/oversized server must not
                        # bypass max_output_chars by pairing a huge text
                        # block with a legitimate image.  Truncating before
                        # wrapping keeps the UNTRUSTED_DATA markers intact.
                        normalized = truncate_multimodal_text_blocks(
                            normalized, _name, _max_chars, current_oversized_handler()
                        )
                        normalized = wrap_multimodal_text_blocks(normalized, source=f"mcp:{_name}")
            except TimeoutError:
                error_msg = f"MCP tool '{_name}' timed out after {_timeout}s. Server may be slow or unresponsive."
                logger.error(error_msg)
                return MCPToolFailure(error_msg)
            except (NotImplementedError, ValueError, TypeError) as exc:
                error_msg = f"MCP tool '{_name}' returned unsupported content: {exc}"
                logger.warning(error_msg)
                return MCPToolFailure(redact_sensitive_text(error_msg))

            # ext-apps emission runs outside the call-timeout budget so a
            # slow progress sink can never turn a healthy tool call into a
            # spurious timeout.
            await emit_mcp_app_event(raw, _name, _owner)
            return normalized

        tool.coroutine = _timeout_wrapper
        # Override response_format to prevent ToolNode from tuple-destructuring
        if hasattr(tool, "response_format"):
            tool.response_format = "content"
