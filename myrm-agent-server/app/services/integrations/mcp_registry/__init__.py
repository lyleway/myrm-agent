"""MCP registry package: the client behind Settings → MCP → Registry.

[INPUT]
- app.services.integrations.mcp_registry.client (POS: read-through registry client with a short-lived cache)

[OUTPUT]
- MCPRegistryError: the registry could not be queried
- MCPRegistryService: ``search`` with a short-lived cache
- get_mcp_registry: module-level singleton accessor

[POS]
Facade of the package. Callers import the client from here; ``upstream`` (registry wire models) and ``install`` (install
options of a listed server) are the client's own steps and are not part of the public surface.
"""

from .client import MCPRegistryError, MCPRegistryService, get_mcp_registry

__all__ = ["MCPRegistryError", "MCPRegistryService", "get_mcp_registry"]
