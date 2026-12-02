"""OpenAPI Bridge request mapping.

Splits the flat arguments a model or a script supplies into the parts of an HTTP request.

[INPUT]
- .config::ParsedEndpoint (POS: endpoint metadata model)
- .endpoint_tool::path_parameter_names (POS: the path parameters of an endpoint)
- mcp.schema.coerce::coerce_arguments_by_schema (POS: schema-driven argument coercion)

[OUTPUT]
- RequestParts: the path values, query values and body of one request
- split_arguments: map the arguments of a call onto the request parts of an endpoint

[POS]
Shared by the direct tool of an endpoint and the script call of the same endpoint, so one argument set always becomes
the same request.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from myrm_agent_harness.toolkits.mcp.schema import coerce_arguments_by_schema

from .config import ParsedEndpoint
from .endpoint_tool import path_parameter_names

_BODY_ARGUMENTS = frozenset({"body", "_body", "request_body"})
_QUERY_BODYLESS_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "DELETE"})

type RequestBody = dict[str, object] | list[object] | str | None


@dataclass(frozen=True, slots=True)
class RequestParts:
    """The path values, the query values and the body of one request."""

    path_params: dict[str, str]
    query_params: dict[str, str]
    body: RequestBody


def split_arguments(endpoint: ParsedEndpoint, arguments: Mapping[str, object]) -> RequestParts:
    """Map *arguments* onto the request parts of *endpoint*.

    The arguments are first coerced against the endpoint's parameter schema (string ``"25"`` to int, big-int
    precision preserved). Path parameters fill the URL; a declared query parameter goes to the query string; every
    other declared field belongs to the JSON body. A spec that declares no schema sends the fields of a GET, HEAD,
    OPTIONS or DELETE as query values and those of every other method as body fields.

    Raises:
        TypeError: a field cannot be merged into a request body that is not an object
    """
    schema = endpoint.param_schema
    coerced = coerce_arguments_by_schema(schema, dict(arguments))
    path_keys = path_parameter_names(endpoint)
    query_keys = endpoint.query_param_keys
    bodyless = endpoint.method in _QUERY_BODYLESS_METHODS

    path_params: dict[str, str] = {}
    query_params: dict[str, str] = {}
    body: RequestBody = None

    for key, value in coerced.items():
        if key in path_keys:
            path_params[key] = str(value)
        elif key in _BODY_ARGUMENTS:
            body = _whole_body(value)
        elif key in query_keys if schema else bodyless:
            if value is not None:
                query_params[key] = serialize_query_value(value)
        else:
            if body is None:
                body = {}
            if not isinstance(body, dict):
                raise TypeError(f"Cannot merge field '{key}' into a non-object request body")
            body[key] = value
    return RequestParts(path_params, query_params, body)


def _whole_body(value: object) -> RequestBody:
    """A primitive, array or object request body (a spec-declared ``body`` parameter or an emitted ``_body``) is the
    request body itself, never a nested ``{"body": ...}`` wrapper.

    Schema coercion already parsed JSON containers; a residual string is sent verbatim unless it parses to a JSON
    container, which weak models emit as a stringified object.
    """
    if not isinstance(value, str):
        return cast("RequestBody", value)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return value
    return parsed if isinstance(parsed, dict | list) else value


def serialize_query_value(value: object) -> str:
    """Serialize a query parameter value for the URL query string.

    Objects and arrays encode as compact JSON (``str()`` would emit an invalid Python repr), booleans lowercase per
    URL conventions, scalars plain.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)
