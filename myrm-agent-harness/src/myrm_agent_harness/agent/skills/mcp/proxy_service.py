"""MCP skill proxy: runs the tool calls a PTC script makes against one agent's MCP skills.

[INPUT]
- agent.skills.mcp.cache_policy::get_cache_buckets, is_explicitly_cacheable, make_cache_key, resolve_cache_ttl (POS: PTC result-cache TTL policy)
- agent.skills.mcp.call_backstop::call_within_backstop (POS: outer time bound for one script tool call)
- agent.skills.mcp.result_images::ResultImageStore (POS: saves the pictures a tool returns to a script as files and records where they went)
- agent.skills.mcp.result_parsing::parse_mcp_result (POS: the Python value a script receives for a tool's raw result)
- agent.skills.mcp.schema_doc_utils::normalize_input_schema (POS: extracts and renders JSON Schema constraints as markdown for correct MCP arguments)
- agent.skills.mcp.schema_signature::render_signature (POS: the L2 rendering of an input schema)
- agent.skills.mcp.skill_set::McpSkillSet (POS: the MCP skills one agent can call from a script)
- agent.skills.mcp.tool_name_utils::build_tool_name_map, resolve_mcp_tool_name, suggest_mcp_tool_names (POS: single source of truth for MCP tool name matching)
- backends.skills.types::MCPSkillData, SkillMetadata (POS: skill metadata: frontmatter fields plus load-time computed state)
- toolkits.code_execution.executors.mcp_config::MCPConfigItem (POS: plain data describing the MCP servers visible to one execution)
- toolkits.mcp::MCPConfig (POS: MCP toolkit entry point. Aggregates client management, agent tool fetching, connection pooling, configuration, and security validation for unified MCP protocol support.)
- toolkits.mcp.call_scope::oversized_handler_scope (POS: names the handler that persists the oversized results of this script's calls on a shared session)
- toolkits.mcp.client::MCPServerConfigProtocol (POS: MCP client management layer. Handles MCP server connection config conversion, Client target building, and optional auth/TLS injection.)
- toolkits.mcp.connection_manager::get_mcp_connection_manager (POS: MCP connection pool layer)
- toolkits.mcp.errors::MCPToolFailure (POS: MCP-specific error types; the marked ``str`` a failed call is rendered as)
- toolkits.mcp.schema::prepare_mcp_call_arguments (POS: MCP inbound tool schema normalization; the arguments of a call cleaned against the tool's schema)

[OUTPUT]
- MCPSkillProxyService: invokes the MCP tools of one skill set, with required-argument validation, the session result cache and the pictures of a result saved as files; a skill the host serves itself (OpenAPI) is answered by its own invoker under the same time bound

[POS]
Core logic of a PTC tool call (pure Python). The IPC server builds one service per request from the skills of the
agent it serves, so a call can only reach what that agent's skills name. A call whose arguments and tool name are the
same and that the server's config allowlists (``cache_ttl_seconds`` plus ``cacheable_tools``) is cached per session;
every other call clears the cache, since it may be a write. The raw result passes through the run's
``ResultImageStore`` before it is parsed, so neither the script nor the cache ever holds the pixels of a picture.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.skills.mcp.cache_policy import (
    get_cache_buckets,
    is_explicitly_cacheable,
    make_cache_key,
    resolve_cache_ttl,
)
from myrm_agent_harness.agent.skills.mcp.call_backstop import call_within_backstop
from myrm_agent_harness.agent.skills.mcp.result_images import ResultImageStore
from myrm_agent_harness.agent.skills.mcp.result_parsing import parse_mcp_result
from myrm_agent_harness.toolkits.mcp.call_scope import oversized_handler_scope
from myrm_agent_harness.toolkits.mcp.errors import MCPToolFailure
from myrm_agent_harness.toolkits.mcp.schema import prepare_mcp_call_arguments

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
    from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
    from myrm_agent_harness.toolkits.mcp import MCPConfig

logger = logging.getLogger(__name__)


def _resolve_mcp_input_schema(
    tool_schema_entry: dict[str, object],
) -> dict[str, object]:
    """Normalize MCP tool schema entry to JSON Schema dict."""
    from myrm_agent_harness.agent.skills.mcp.schema_doc_utils import normalize_input_schema

    return normalize_input_schema(tool_schema_entry.get("inputSchema"))


def _missing_required_params_error(
    callable_name: str,
    params: dict[str, object],
    tool_schema_entry: dict[str, object] | None,
) -> str | None:
    """Describe a call that omits required arguments; ``None`` when it is complete.

    ``callable_name`` is the identifier the script imports, so the rendered signature
    can be copied back into the script as written. An unreadable schema yields ``None``
    so the MCP server stays the final judge of what it accepts.
    """
    if not tool_schema_entry:
        return None
    try:
        schema = _resolve_mcp_input_schema(tool_schema_entry)
        required = schema.get("required")
        if not isinstance(required, list) or not required:
            return None
        missing = [name for name in required if isinstance(name, str) and name not in params]
    except Exception:
        return None
    if not missing:
        return None

    from myrm_agent_harness.agent.skills.mcp.schema_signature import render_signature

    return (
        f"Missing required argument(s): {', '.join(missing)}. The tool was NOT invoked. "
        f"Signature: {render_signature(callable_name, schema)}"
    )


class MCPSkillProxyService:
    """Invokes the MCP tools of one agent's skills.

    Serves a script call: finds the skill in the agent's set, cleans the arguments against the tool's schema,
    answers from the session cache when the server's config allows it, and otherwise calls the tool on the warm
    pooled session. The pictures of a result are saved through ``images``; without one they become notes.
    """

    def __init__(self, skills: McpSkillSet, images: ResultImageStore | None = None) -> None:
        self._skills = skills
        self._images = images or ResultImageStore()

    async def invoke_tool(
        self,
        skill_name: str,
        tool_name: str,
        params: dict[str, object],
        *,
        trace_id: str = "-",
        session_id: str = "-",
    ) -> object:
        """Call an MCP tool of the skill set.

        Only a server configured with a positive ``cache_ttl_seconds`` whose ``cacheable_tools`` name the tool is
        cached within the session; every other call is made for real.

        Args:
            skill_name: name of the MCP skill in the set
            tool_name: tool name as the script wrote it
            params: tool arguments
            trace_id: log correlation id of the script's call
            session_id: the caller's session, which isolates the cache

        Returns:
            The tool's result, parsed for the script.

        Raises:
            RuntimeError: the skill or the tool is unknown, or the call failed
            ValueError: the call omits required arguments (the tool was not invoked)
        """
        log_prefix = f"[PTC:{trace_id}]"
        matched_tool = self._skills.resolve_tool(skill_name, tool_name) or tool_name
        skill_meta = self._skills.get(skill_name)
        schema_entry: dict[str, object] | None = None
        if skill_meta and skill_meta.mcp:
            schema_entry = skill_meta.mcp.tool_schemas.get(matched_tool)
        input_schema = _resolve_mcp_input_schema(schema_entry) if isinstance(schema_entry, dict) else None
        cleaned_params = prepare_mcp_call_arguments(params, input_schema)

        cache_key: str | None = None
        cache_ttl = resolve_cache_ttl(skill_meta, matched_tool)
        if cache_ttl is not None:
            server_name = skill_meta.mcp.server if skill_meta and skill_meta.mcp else skill_name
            cache_key = make_cache_key(session_id, server_name, matched_tool, cleaned_params)
            cached_result = get_cache_buckets().get(cache_ttl).get(cache_key)
            if cached_result is not None:
                logger.debug(f"{log_prefix} Cache hit: {skill_name}.{tool_name}")
                return cached_result

        logger.info(f"{log_prefix} Invoking: {skill_name}.{tool_name}")
        logger.debug(f"{log_prefix} Params: {cleaned_params}")

        t0 = time.monotonic()
        result = await self._invoke_in_skill(skill_name, skill_meta, tool_name, cleaned_params)
        elapsed_ms = (time.monotonic() - t0) * 1000

        if cache_key is not None and cache_ttl is not None:
            get_cache_buckets().get(cache_ttl).set(cache_key, result)
        elif not is_explicitly_cacheable(skill_meta, matched_tool):
            # A call that is not on the cache allowlist may be a write, and a server's own claim that it only
            # reads cannot be checked. A write can invalidate list/detail results cached earlier in this
            # session. Clearing all buckets is conservative but avoids stale reads
            # without keeping a second index from session key to bucket.
            get_cache_buckets().clear()

        logger.info(f"{log_prefix} MCP {skill_name}.{tool_name} completed in {elapsed_ms:.0f}ms")
        return result

    async def _invoke_in_skill(
        self,
        skill_name: str,
        skill_meta: SkillMetadata | None,
        tool_name: str,
        params: dict[str, object],
    ) -> object:
        """Resolve the tool inside the skill and call it.

        Raises:
            RuntimeError: the skill is not in the set, is not an MCP skill, or has no such tool
            ValueError: the call omits required arguments (the tool was not invoked)
        """
        from myrm_agent_harness.agent.skills.mcp.tool_name_utils import (
            build_tool_name_map,
            resolve_mcp_tool_name,
            suggest_mcp_tool_names,
        )

        if not skill_meta:
            raise RuntimeError(f"Skill not found: {skill_name}")

        if not skill_meta.is_mcp_skill:
            raise RuntimeError(f"Skill '{skill_name}' is not an MCP skill")

        assert skill_meta.mcp is not None

        matched_tool_name = resolve_mcp_tool_name(tool_name, skill_meta.mcp.tools)
        if not matched_tool_name:
            closest = suggest_mcp_tool_names(tool_name, skill_meta.mcp.tools)
            raise RuntimeError(
                f"Tool '{tool_name}' not found in MCP skill '{skill_name}'. Closest names: {', '.join(closest)}"
            )

        # Raised, not returned: a script that gets a dict back treats it as the tool's
        # result and fails later, far from the cause, after charging the call budget.
        missing_error = _missing_required_params_error(
            build_tool_name_map(skill_meta.mcp.tools)[matched_tool_name],
            params,
            skill_meta.mcp.tool_schemas.get(matched_tool_name),
        )
        if missing_error is not None:
            raise ValueError(missing_error)

        if skill_meta.mcp.invoker is not None:
            return await self._invoke_hosted(skill_meta.mcp, matched_tool_name, params)
        return await self._find_and_invoke(
            self._convert_skill_meta_config(skill_meta), skill_meta.mcp.server, matched_tool_name, params
        )

    async def _invoke_hosted(self, data: MCPSkillData, tool_name: str, params: dict[str, object]) -> object:
        """Call a function the host answers itself, under the outer time bound an MCP call has.

        The skill's config carries the longest one call may take, so the script's run time and this bound are sized
        the way they are for an MCP server.

        Raises:
            Exception: whatever the invoker raises for a failed call; a failure is raised, not returned, so a script
                never takes the text of an error for data and the read cache never keeps it.
            TimeoutError: the host never answered within the skill's limit.
        """
        from myrm_agent_harness.toolkits.code_execution.executors.mcp_config import MCPConfigItem

        assert data.invoker is not None
        return await call_within_backstop(
            data.invoker(tool_name, params),
            execute_timeouts=[item.execute_timeout for item in MCPConfigItem.from_dict_list(data.config)],
            label=f"{data.server}.{tool_name}",
        )

    async def _find_and_invoke(
        self,
        mcp_config: list[MCPConfig],
        mcp_server: str,
        tool_name: str,
        params: dict[str, object],
    ) -> object:
        """Invoke an MCP tool on the warm pooled session.

        The connection manager keeps one persistent, already-initialized session
        per server, so the call reuses the live process/connection instead of
        spawning a fresh subprocess and re-running ``initialize`` each time.
        Server- and tool-name variant resolution is handled by the connection.

        Raises:
            RuntimeError: if the server or tool cannot be found, or the call
                failed. A failure is raised, not returned: a script would take
                the text for data and the read cache would keep it.
            TimeoutError: if the session never answered within its limit.
        """
        from typing import cast

        from myrm_agent_harness.toolkits.mcp.client import MCPServerConfigProtocol
        from myrm_agent_harness.toolkits.mcp.connection_manager import get_mcp_connection_manager

        manager = await get_mcp_connection_manager()
        # MCPConfig implements MCPServerConfigProtocol — safe structural cast.
        config_as_protocol = cast("list[MCPServerConfigProtocol]", mcp_config)
        conn = await manager.get_connection(config_as_protocol)

        # Every config of a skill carries the handler of the chat that registered it; the pooled session holds none.
        handler = next((getattr(cfg, "oversized_result_handler", None) for cfg in mcp_config), None)
        with oversized_handler_scope(handler):
            raw_result = await call_within_backstop(
                conn.call(mcp_server, tool_name, params),
                execute_timeouts=[cfg.execute_timeout for cfg in mcp_config],
                label=f"{mcp_server}.{tool_name}",
            )
        if isinstance(raw_result, MCPToolFailure):
            raise RuntimeError(str(raw_result))
        return parse_mcp_result(await self._images.externalize(raw_result))

    def _convert_skill_meta_config(self, skill_meta: SkillMetadata) -> list[MCPConfig]:
        """The skill's saved MCP config as ``MCPConfig`` objects.

        Raises:
            RuntimeError: the skill is not an MCP skill or its config is missing
        """
        from myrm_agent_harness.toolkits.mcp import MCPConfig

        if not skill_meta.is_mcp_skill or not skill_meta.mcp:
            raise RuntimeError(f"Skill '{skill_meta.name}' is not an MCP skill")

        mcp_config_raw = skill_meta.mcp.config
        if not mcp_config_raw:
            raise RuntimeError(f"mcp_config not found in skill metadata for: {skill_meta.name}")

        mcp_config: list[MCPConfig] = []
        for cfg in mcp_config_raw:
            if isinstance(cfg, dict):
                mcp_config.append(MCPConfig(**cfg))  # type: ignore[arg-type]
            elif isinstance(cfg, MCPConfig):
                mcp_config.append(cfg)
        return mcp_config
