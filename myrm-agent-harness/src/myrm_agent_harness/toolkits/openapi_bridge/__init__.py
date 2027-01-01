"""OpenAPI Bridge Toolkit.

Provides zero-code integration of REST APIs via OpenAPI/Swagger specifications.
Parses OpenAPI 3.x and Swagger 2.0 specs, generates LangChain StructuredTool
instances with namespace isolation, authentication injection, and endpoint selection,
and exposes a service whose schema is too large to bind as tools to scripts instead.

Usage::

    from myrm_agent_harness.toolkits.openapi_bridge import (
        OpenAPIBridge,
        OpenAPIServiceConfig,
    )

    config = OpenAPIServiceConfig(
        name="petstore",
        spec_url="https://petstore3.swagger.io/api/v3/openapi.json",
        selected_endpoints=["findPetsByStatus", "getPetById"],
    )

    bridge = OpenAPIBridge()
    tools = await bridge.get_tools(config)
    # tools are ready for agent action space injection
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.openapi_bridge.config import (
        AuthConfig,
        AuthType,
        OpenAPIServiceConfig,
        ParsedEndpoint,
    )
    from myrm_agent_harness.toolkits.openapi_bridge.endpoint_tool import OUTPUT_SCHEMA_KEY, EndpointTool
    from myrm_agent_harness.toolkits.openapi_bridge.errors import OpenAPICallError, OpenAPIHttpError
    from myrm_agent_harness.toolkits.openapi_bridge.http_executor import OpenAPIExecutor
    from myrm_agent_harness.toolkits.openapi_bridge.service import OpenAPIService
    from myrm_agent_harness.toolkits.openapi_bridge.spec_parser import (
        ParsedSpec,
        parse_spec_from_content,
        parse_spec_from_url,
    )
    from myrm_agent_harness.toolkits.openapi_bridge.tool_generator import OpenAPIBridge, generate_tools

_EXPORTS: dict[str, tuple[str, str]] = {
    "OUTPUT_SCHEMA_KEY": ("myrm_agent_harness.toolkits.openapi_bridge.endpoint_tool", "OUTPUT_SCHEMA_KEY"),
    "AuthConfig": ("myrm_agent_harness.toolkits.openapi_bridge.config", "AuthConfig"),
    "AuthType": ("myrm_agent_harness.toolkits.openapi_bridge.config", "AuthType"),
    "EndpointTool": ("myrm_agent_harness.toolkits.openapi_bridge.endpoint_tool", "EndpointTool"),
    "OpenAPIBridge": ("myrm_agent_harness.toolkits.openapi_bridge.tool_generator", "OpenAPIBridge"),
    "OpenAPICallError": ("myrm_agent_harness.toolkits.openapi_bridge.errors", "OpenAPICallError"),
    "OpenAPIExecutor": ("myrm_agent_harness.toolkits.openapi_bridge.http_executor", "OpenAPIExecutor"),
    "OpenAPIHttpError": ("myrm_agent_harness.toolkits.openapi_bridge.errors", "OpenAPIHttpError"),
    "OpenAPIService": ("myrm_agent_harness.toolkits.openapi_bridge.service", "OpenAPIService"),
    "OpenAPIServiceConfig": ("myrm_agent_harness.toolkits.openapi_bridge.config", "OpenAPIServiceConfig"),
    "ParsedEndpoint": ("myrm_agent_harness.toolkits.openapi_bridge.config", "ParsedEndpoint"),
    "ParsedSpec": ("myrm_agent_harness.toolkits.openapi_bridge.spec_parser", "ParsedSpec"),
    "generate_tools": ("myrm_agent_harness.toolkits.openapi_bridge.tool_generator", "generate_tools"),
    "parse_spec_from_content": ("myrm_agent_harness.toolkits.openapi_bridge.spec_parser", "parse_spec_from_content"),
    "parse_spec_from_url": ("myrm_agent_harness.toolkits.openapi_bridge.spec_parser", "parse_spec_from_url"),
}

__all__ = [
    "OUTPUT_SCHEMA_KEY",
    "AuthConfig",
    "AuthType",
    "EndpointTool",
    "OpenAPIBridge",
    "OpenAPICallError",
    "OpenAPIExecutor",
    "OpenAPIHttpError",
    "OpenAPIService",
    "OpenAPIServiceConfig",
    "ParsedEndpoint",
    "ParsedSpec",
    "generate_tools",
    "parse_spec_from_content",
    "parse_spec_from_url",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
