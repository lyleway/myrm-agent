"""OpenAPI Bridge Tool Generator.

Turns an OpenAPI service config into an ``OpenAPIService`` (or, for callers that only want tools, LangChain tools), and
caches the parsed spec.

[INPUT]
- .service::OpenAPIService (POS: the endpoints of one service behind one executor)
- .spec_parser::ParsedSpec (POS: parsed spec intermediate representation)
- .config::OpenAPIServiceConfig (POS: configuration models)

[OUTPUT]
- generate_tools: Convert OpenAPIServiceConfig + ParsedSpec into list[BaseTool]
- OpenAPIBridge: High-level facade for spec parsing, service loading and tool generation

[POS]
OpenAPI Bridge entry point. Tool names are namespaced ``{service_name}_{operation_id}`` so two services never collide.
"""

from __future__ import annotations

import logging
import time
from typing import ClassVar

from langchain_core.tools import BaseTool

from .config import OpenAPIServiceConfig
from .service import OpenAPIService
from .spec_parser import ParsedSpec, parse_spec_from_content, parse_spec_from_url

logger = logging.getLogger(__name__)


async def generate_tools(
    config: OpenAPIServiceConfig,
    spec: ParsedSpec,
) -> list[BaseTool]:
    """Generate one LangChain tool per selected, non-deprecated endpoint of a service.

    Raises:
        ValueError: neither the config nor the spec names a base URL
    """
    return OpenAPIService(config, spec).direct_tools()


class OpenAPIBridge:
    """High-level facade for OpenAPI service integration.

    Handles the full flow: config → parse spec → service or tools.
    Includes TTL-based spec caching to avoid redundant remote fetches.

    Example::

        bridge = OpenAPIBridge()
        tools = await bridge.get_tools(config)
    """

    _spec_cache: ClassVar[dict[str, tuple[float, ParsedSpec]]] = {}
    _CACHE_TTL_SECONDS: float = 300.0

    async def load_service(self, config: OpenAPIServiceConfig) -> OpenAPIService:
        """Parse the spec of a service config and bind it to an executor.

        Raises:
            ValueError: If spec cannot be parsed or no base URL available
        """
        return OpenAPIService(config, await self._parse_spec(config))

    async def get_tools(self, config: OpenAPIServiceConfig) -> list[BaseTool]:
        """Parse spec and generate tools from an OpenAPI service config.

        Args:
            config: Complete service configuration

        Returns:
            List of LangChain tools ready for agent use

        Raises:
            ValueError: If spec cannot be parsed or no base URL available
        """
        return (await self.load_service(config)).direct_tools()

    async def get_tools_batch(self, configs: list[OpenAPIServiceConfig]) -> list[BaseTool]:
        """Generate tools from multiple OpenAPI service configs.

        Args:
            configs: List of service configurations

        Returns:
            Combined list of tools from all enabled services
        """
        all_tools: list[BaseTool] = []
        for cfg in configs:
            if not cfg.enabled:
                continue
            try:
                tools = await self.get_tools(cfg)
                all_tools.extend(tools)
            except Exception as e:
                logger.error("Failed to generate tools for service '%s': %s", cfg.name, e)
        return all_tools

    async def preview_spec(self, config: OpenAPIServiceConfig) -> ParsedSpec:
        """Parse and return spec metadata without generating tools.

        Used by frontend for endpoint preview/selection.
        """
        return await self._parse_spec(config)

    @classmethod
    async def _parse_spec(cls, config: OpenAPIServiceConfig) -> ParsedSpec:
        """Parse spec from URL or inline content with TTL caching."""
        cache_key = config.spec_url or hash(config.spec_content or "")
        cache_key_str = str(cache_key)

        cached = cls._spec_cache.get(cache_key_str)
        if cached:
            timestamp, spec = cached
            if time.time() - timestamp < cls._CACHE_TTL_SECONDS:
                return spec

        if config.spec_url:
            spec = await parse_spec_from_url(config.spec_url)
        elif config.spec_content:
            spec = parse_spec_from_content(config.spec_content)
        else:
            raise ValueError("No spec source configured")

        cls._spec_cache[cache_key_str] = (time.time(), spec)
        return spec


__all__ = [
    "OpenAPIBridge",
    "generate_tools",
]
