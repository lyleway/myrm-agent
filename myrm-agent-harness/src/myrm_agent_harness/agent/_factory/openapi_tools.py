"""OpenAPI services as direct tools — loading, the load-failure contract and the Turn1 schema budget.

[INPUT]
- agent._factory.mcp_routing::AGGREGATE_DIRECT_TOKEN_BUDGET, estimate_schema_tokens (POS: MCP hybrid direct/PTC routing and its token budget)
- agent._factory.mcp_surface::MCPSurfaceMode, parse_mcp_surface_mode (POS: the surface mode an agent spec selects)
- agent.config.exceptions::ConfigIncompleteError (POS: the user-facing error of an agent configuration that cannot work)
- toolkits.openapi_bridge::OpenAPIBridge, OpenAPIServiceConfig (POS: turns an OpenAPI spec into tools)

[OUTPUT]
- load_openapi_direct_tools(): the tools of the spec's enabled OpenAPI services, bound directly in Turn1

[POS]
The OpenAPI half of SkillAgent assembly. An enabled service that yields no tool, or schemas over the Turn1 direct
budget outside DIRECT_FC mode, stop the assembly with a ``ConfigIncompleteError`` the user can act on.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

    from myrm_agent_harness.agent.types import AgentRuntimeSpec

logger = logging.getLogger(__name__)


async def load_openapi_direct_tools(spec: AgentRuntimeSpec) -> list[BaseTool]:
    """Load the tools of every enabled OpenAPI service of *spec*; empty when it names none.

    Raises:
        ConfigIncompleteError: services are enabled but produced no tool, or their schemas exceed the Turn1 direct
            budget while the surface mode is not DIRECT_FC.
    """
    openapi_direct_tools: list[BaseTool] = []
    if spec.openapi_services:
        from myrm_agent_harness.agent.config.exceptions import (
            ConfigIncompleteError,
        )
        from myrm_agent_harness.toolkits.openapi_bridge import (
            OpenAPIBridge,
            OpenAPIServiceConfig,
        )

        bridge = OpenAPIBridge()
        openapi_all: list[BaseTool] = []
        enabled_openapi_count = 0
        for svc_dict in spec.openapi_services:
            try:
                svc_config = OpenAPIServiceConfig.model_validate(svc_dict)
                if svc_config.enabled:
                    enabled_openapi_count += 1
                    svc_tools = await bridge.get_tools(svc_config)
                    openapi_all.extend(svc_tools)
            except Exception as e:
                logger.warning(f"Failed to load OpenAPI service: {e}")

        if enabled_openapi_count > 0 and not openapi_all:
            raise ConfigIncompleteError(
                user_friendly_message={
                    "en": (
                        "OpenAPI services are enabled but no tools were loaded. "
                        "Check spec URL/content, authentication, and selected endpoints."
                    ),
                    "zh": ("已启用 OpenAPI 服务但未加载任何工具。请检查 spec URL/内容、认证配置及已选 endpoint。"),
                },
                technical_details=(f"{enabled_openapi_count} enabled OpenAPI service(s) produced 0 tools"),
                resolution_steps=[
                    "Open Agent settings → OpenAPI services",
                    "Verify spec URL or inline spec content loads correctly",
                    "Check auth credentials and selected endpoints",
                    "Save the agent and retry",
                ],
                error_code="openapi_load_failed",
            )

        if openapi_all:
            from myrm_agent_harness.agent._factory.mcp_routing import (
                AGGREGATE_DIRECT_TOKEN_BUDGET,
                estimate_schema_tokens,
            )
            from myrm_agent_harness.agent._factory.mcp_surface import (
                MCPSurfaceMode,
                parse_mcp_surface_mode,
            )

            openapi_tokens = estimate_schema_tokens(openapi_all)
            surface = parse_mcp_surface_mode(spec.mcp_surface_mode)
            if surface != MCPSurfaceMode.DIRECT_FC and openapi_tokens > AGGREGATE_DIRECT_TOKEN_BUDGET:
                raise ConfigIncompleteError(
                    user_friendly_message={
                        "en": (
                            f"OpenAPI tool schemas (~{openapi_tokens} tokens) exceed the "
                            f"Turn1 direct budget ({AGGREGATE_DIRECT_TOKEN_BUDGET}). "
                            "Reduce selected endpoints in Agent settings."
                        ),
                        "zh": (
                            f"OpenAPI 工具 schema（约 {openapi_tokens} tokens）超出 Turn1 "
                            f"直接绑定预算（{AGGREGATE_DIRECT_TOKEN_BUDGET}）。"
                            "请在 Agent 设置中减少已选 endpoint。"
                        ),
                    },
                    technical_details=(
                        f"OpenAPI schema ~{openapi_tokens} tokens exceeds direct budget {AGGREGATE_DIRECT_TOKEN_BUDGET}"
                    ),
                    resolution_steps=[
                        "Open Agent settings → OpenAPI services",
                        "Reduce selected endpoints per service",
                        "Save the agent and retry",
                    ],
                    error_code="openapi_direct_budget_exceeded",
                )
            else:
                openapi_direct_tools = openapi_all
                logger.info(
                    "OpenAPI Bridge: generated %d direct tools (~%d tokens)",
                    len(openapi_all),
                    openapi_tokens,
                )

    return openapi_direct_tools
