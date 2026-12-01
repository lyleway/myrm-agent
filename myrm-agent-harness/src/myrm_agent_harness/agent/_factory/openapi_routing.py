"""OpenAPI side of external-tool routing: load the services an agent has enabled.

[INPUT]
- agent.config.exceptions::ConfigIncompleteError (POS: the user-facing error of an agent configuration that cannot work)
- toolkits.openapi_bridge::OpenAPIBridge, OpenAPIService, OpenAPIServiceConfig (POS: turns an OpenAPI spec into endpoints an agent can call)

[OUTPUT]
- load_openapi_services(): the enabled services that loaded with at least one endpoint

[POS]
The OpenAPI half of ``external_tools.route_external_tools``. A service offers its own tools (``direct_tools()``) and
costs ``direct_schema_tokens()`` when bound as tools, and ``agent.skills.mcp.openapi_skill`` turns it into a script
skill; which of the two it gets is decided together with the MCP servers (``direct_budget``). Enabled services that
yield no endpoint stop the assembly with a ``ConfigIncompleteError`` the user can act on.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.config.exceptions import ConfigIncompleteError

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIService

logger = logging.getLogger(__name__)


async def load_openapi_services(service_configs: Sequence[Mapping[str, object]]) -> list[OpenAPIService]:
    """The enabled services of *service_configs* that loaded with at least one endpoint.

    A service that fails to load or offers no endpoint is skipped with a warning, not fatal.

    Raises:
        ConfigIncompleteError: services are enabled but none yielded an endpoint
    """
    from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIBridge, OpenAPIServiceConfig

    bridge = OpenAPIBridge()
    enabled = 0
    services: list[OpenAPIService] = []
    for raw in service_configs:
        try:
            config = OpenAPIServiceConfig.model_validate(raw)
            if not config.enabled:
                continue
            enabled += 1
            service = await bridge.load_service(config)
        except Exception as exc:
            logger.warning("Failed to load OpenAPI service: %s", exc)
            continue
        if service.endpoint_count == 0:
            logger.warning("OpenAPI service '%s' has no endpoint to offer", service.name)
            continue
        services.append(service)

    if enabled and not services:
        raise ConfigIncompleteError(
            user_friendly_message={
                "en": (
                    "OpenAPI services are enabled but no tools were loaded. "
                    "Check spec URL/content, authentication, and selected endpoints."
                ),
                "zh": "已启用 OpenAPI 服务但未加载任何工具。请检查 spec URL/内容、认证配置及已选 endpoint。",
            },
            technical_details=f"{enabled} enabled OpenAPI service(s) produced 0 tools",
            resolution_steps=[
                "Open Agent settings → OpenAPI services",
                "Verify spec URL or inline spec content loads correctly",
                "Check auth credentials and selected endpoints",
                "Save the agent and retry",
            ],
            error_code="openapi_load_failed",
        )
    return services
