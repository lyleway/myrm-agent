"""The benchmark's API surface rendered as an OpenAPI 3 document.

[INPUT]
- .catalog::build_catalog, object_schema, Schema (POS: the deterministic tool surface and its schemas)
- .vocabulary::ACTIONS (POS: HTTP method and path shape of each action)

[OUTPUT]
- build_openapi_spec(): a JSON OpenAPI document with one operation per tool of the first N, bodies as ``$ref`` components

[POS]
Feeds ``OpenAPIBridge`` the same operations the MCP catalogs hold, so a volume read from an OpenAPI source and from an MCP
source differ by the bridge's own schema handling and by nothing in the workload.
"""

from __future__ import annotations

import json

from tests.performance.ptc_bench.catalog import Schema, build_catalog, object_schema
from tests.performance.ptc_bench.vocabulary import ACTIONS


def _properties(schema: Schema) -> dict[str, Schema]:
    properties = schema.get("properties")
    return (
        {name: value for name, value in properties.items() if isinstance(value, dict)}
        if isinstance(properties, dict)
        else {}
    )


def _required(schema: Schema) -> tuple[str, ...]:
    required = schema.get("required")
    return tuple(str(name) for name in required) if isinstance(required, list) else ()


def build_openapi_spec(operations: int) -> str:
    """One operation per tool of the first *operations*; a call that sends data gets a ``$ref`` body component."""
    paths: dict[str, dict[str, object]] = {}
    components: dict[str, Schema] = {}
    for tool in build_catalog(operations):
        action = ACTIONS[tool.action]
        path = f"/{tool.server}/{tool.resource.plural.replace(' ', '-')}{action.path_suffix}"
        properties = _properties(tool.input_schema)
        required = _required(tool.input_schema)
        parameters: list[dict[str, object]] = []
        if "{id}" in path:
            parameters.append({"name": "id", "in": "path", "required": True, "schema": {"type": "string"}})
        operation: dict[str, object] = {
            "operationId": tool.name,
            "summary": tool.description.split(". ")[0].rstrip("."),
            "description": tool.description,
            "tags": [tool.server],
            "responses": {"200": {"description": "The result."}},
        }
        carried = {name: schema for name, schema in properties.items() if name != "id"}
        if action.method == "GET":
            parameters += [
                {"name": name, "in": "query", "required": name in required, "schema": schema}
                for name, schema in carried.items()
            ]
        else:
            body = f"{tool.name[:1].upper()}{tool.name[1:]}Body"
            components[body] = object_schema(carried, tuple(name for name in required if name in carried))
            operation["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{body}"}}},
            }
        operation["parameters"] = parameters
        paths.setdefault(path, {})[action.method.lower()] = operation
    document = {
        "openapi": "3.0.3",
        "info": {"title": "Benchmark API", "version": "1.0.0"},
        "servers": [{"url": "https://api.benchmark.test"}],
        "paths": paths,
        "components": {"schemas": components},
    }
    return json.dumps(document, sort_keys=True)
