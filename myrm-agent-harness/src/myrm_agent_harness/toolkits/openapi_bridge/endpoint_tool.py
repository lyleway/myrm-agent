"""OpenAPI Bridge endpoint tool description.

The name, description and input/output shape one endpoint presents, whether a model reads them as a tool schema or a
script reads them as a function document.

[INPUT]
- .config::ParsedEndpoint (POS: endpoint metadata model)

[OUTPUT]
- EndpointTool: name, description, input schema and output shape of one endpoint
- describe_endpoint: build the EndpointTool of an endpoint under a given name
- OUTPUT_SCHEMA_KEY: metadata key under which a tool carries the shape of its result

[POS]
The one place that turns a ``ParsedEndpoint`` into what a reader sees. Direct tools, the token estimate that routes a
service, and the function documents of a script skill are all built from it, so they cannot disagree.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import ParsedEndpoint

OUTPUT_SCHEMA_KEY = "mcp_output_schema"
"""Metadata key a tool carries the shape of its result under; MCP tools use the same key."""

PATH_PARAM_PATTERN = re.compile(r"\{(\w+)\}")

_DESCRIPTION_LINE_CHARS = 200


@dataclass(frozen=True, slots=True)
class EndpointTool:
    """What one endpoint looks like to a reader: it answers ``name``, ``description``, ``args_schema`` and ``metadata``
    the way a LangChain tool does, so the documents built for MCP tools read it unchanged."""

    name: str
    description: str
    args_schema: dict[str, object]
    metadata: dict[str, object] = field(default_factory=dict)


def describe_endpoint(name: str, endpoint: ParsedEndpoint) -> EndpointTool:
    """The tool an endpoint presents under *name*."""
    metadata: dict[str, object] = {}
    if endpoint.response_schema:
        metadata[OUTPUT_SCHEMA_KEY] = endpoint.response_schema
    return EndpointTool(
        name=name,
        description=_describe(endpoint),
        args_schema=_input_schema(endpoint),
        metadata=metadata,
    )


def path_parameter_names(endpoint: ParsedEndpoint) -> set[str]:
    """The path parameters of an endpoint: those its schema declares, plus every one named in the path template.

    The template is read as well so a parameter a sloppy spec leaves undeclared still lands in the URL."""
    return endpoint.path_param_keys | set(PATH_PARAM_PATTERN.findall(endpoint.path))


def _describe(endpoint: ParsedEndpoint) -> str:
    location = f"[{endpoint.method} {endpoint.path}]"
    if endpoint.summary:
        return f"{endpoint.summary} {location}"
    if endpoint.description:
        first_line = endpoint.description.split("\n")[0].strip()
        if len(first_line) > _DESCRIPTION_LINE_CHARS:
            first_line = f"{first_line[:_DESCRIPTION_LINE_CHARS]}..."
        if first_line:
            return f"{first_line} {location}"
    return location


def _input_schema(endpoint: ParsedEndpoint) -> dict[str, object]:
    """The spec's merged parameter schema; path parameters alone for a spec that declares none; else an empty object."""
    if endpoint.param_schema:
        return endpoint.param_schema
    names = sorted(path_parameter_names(endpoint))
    if not names:
        return {"type": "object", "properties": {}}
    return {
        "type": "object",
        "properties": {name: {"type": "string", "description": f"Path parameter: {name}"} for name in names},
        "required": names,
    }
