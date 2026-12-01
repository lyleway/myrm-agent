"""OpenAPI Bridge response schema excerpt.

Reads the success response of an operation and reduces its schema to a small structural excerpt that the PTC
documents print as the return shape of the function.

[INPUT]
- param_schema::lookup_ref_target (POS: local ``#/...`` pointer resolution)

[OUTPUT]
- extract_response_schema: the excerpt of the success response schema of one operation, or ``None``

[POS]
OpenAPI Bridge response excerpt. A response schema of a real API (an order, a cluster, a charge) can reach through
hundreds of referenced objects, so the excerpt is bounded in depth, in properties per object and in nodes in all:
what it cannot show it names by type only. It is read by scripts and never sent to a model on every turn.
"""

from __future__ import annotations

from .param_schema import lookup_ref_target

_MAX_DEPTH = 4
"""Levels of nested objects and arrays an excerpt expands; deeper ones are named by type only."""

_MAX_PROPERTIES = 40
"""Properties kept per object."""

_MAX_NODES = 120
"""Schema nodes one excerpt may hold, shallow ones included; an object stops listing properties when it is spent."""

_MAX_BRANCHES = 4
"""Branches kept of a ``oneOf`` / ``anyOf``."""

type _Schema = dict[str, object]


def extract_response_schema(
    operation: dict[str, object],
    *,
    is_swagger_2: bool,
    root: dict[str, object],
) -> _Schema | None:
    """The excerpt of the success response schema of *operation*.

    ``root`` holds the containers a ``$ref`` can point into (``components``, ``definitions``, ``responses``). The
    success response is the lowest 2xx status, else ``default``; a response without a JSON-compatible schema yields
    ``None``.
    """
    responses = operation.get("responses")
    if not isinstance(responses, dict):
        return None
    response = _success_response(responses)
    if response is None:
        return None
    response = _deref(response, root, frozenset())[0] or {}
    schema = _declared_schema(response, is_swagger_2=is_swagger_2)
    if schema is None:
        return None
    return _excerpt(schema, root, _Budget(), 0, frozenset()) or None


def _success_response(responses: dict[object, object]) -> dict[str, object] | None:
    # A YAML spec writes ``200:`` as an int key next to ``"2XX"``, so the codes are ordered as text.
    for code in sorted((key for key in responses if str(key).startswith("2")), key=str):
        candidate = responses[code]
        if isinstance(candidate, dict):
            return candidate
    fallback = responses.get("default")
    return fallback if isinstance(fallback, dict) else None


def _declared_schema(response: dict[str, object], *, is_swagger_2: bool) -> _Schema | None:
    if is_swagger_2:
        schema = response.get("schema")
        return schema if isinstance(schema, dict) else None
    content = response.get("content")
    if not isinstance(content, dict):
        return None
    media = content.get("application/json")
    if not isinstance(media, dict):
        media = next(
            (value for key, value in content.items() if isinstance(value, dict) and "json" in str(key).lower()),
            None,
        )
    if not isinstance(media, dict):
        media = content.get("*/*")
    if not isinstance(media, dict):
        return None
    schema = media.get("schema")
    return schema if isinstance(schema, dict) else None


class _Budget:
    """The nodes one excerpt may still hold."""

    def __init__(self) -> None:
        self.nodes = _MAX_NODES

    def take(self) -> bool:
        if self.nodes <= 0:
            return False
        self.nodes -= 1
        return True


def _deref(node: _Schema, root: dict[str, object], seen: frozenset[str]) -> tuple[_Schema | None, frozenset[str]]:
    """Follow ``$ref`` links to the schema they name; ``None`` for a cycle or a pointer that leads nowhere."""
    while isinstance(node.get("$ref"), str):
        ref = str(node["$ref"])
        if ref in seen:
            return None, seen
        target = lookup_ref_target(ref, root)
        if target is None:
            return None, seen
        node, seen = target, seen | {ref}
    return node, seen


def _excerpt(
    node: _Schema, root: dict[str, object], budget: _Budget, depth: int, seen: frozenset[str]
) -> _Schema | None:
    """The excerpt of *node*; ``None`` when the budget is already spent, so the caller stops listing siblings."""
    if not budget.take():
        return None
    resolved, seen = _deref(node, root, seen)
    if resolved is None:
        return {"type": "object"}
    kind = _kind(resolved)
    if depth >= _MAX_DEPTH:
        return _typed(kind, resolved)

    branches = _branches(resolved)
    if branches:
        parts = [_excerpt(branch, root, budget, depth + 1, seen) for branch in branches[:_MAX_BRANCHES]]
        return {"oneOf": [part for part in parts if part is not None]}

    if kind == "array":
        items = resolved.get("items")
        shown = _excerpt(items, root, budget, depth + 1, seen) if isinstance(items, dict) else None
        return _typed(kind, resolved, items=shown) if shown is not None else _typed(kind, resolved)

    if kind == "object":
        properties, required = _object_members(resolved, root, seen)
        shown_properties: dict[str, object] = {}
        for name, info in list(properties.items())[:_MAX_PROPERTIES]:
            member = _excerpt(info, root, budget, depth + 1, seen) if isinstance(info, dict) else None
            if member is None:
                break
            shown_properties[str(name)] = member
        if not shown_properties:
            return _typed(kind, resolved)
        excerpt = _typed("object", resolved, properties=shown_properties)
        kept = [name for name in required if name in shown_properties]
        if kept:
            excerpt["required"] = kept
        return excerpt

    return _typed(kind, resolved)


def _kind(schema: _Schema) -> str:
    declared = schema.get("type")
    if isinstance(declared, str):
        return declared
    if "properties" in schema or "allOf" in schema:
        return "object"
    if "items" in schema:
        return "array"
    return ""


def _typed(kind: str, source: _Schema, **extra: object) -> _Schema:
    """A node of *kind*; a ``nullable`` source also admits ``null``."""
    if not kind:
        return dict(extra)
    declared: object = [kind, "null"] if source.get("nullable") is True else kind
    return {"type": declared, **extra}


def _branches(schema: _Schema) -> list[_Schema]:
    for key in ("oneOf", "anyOf"):
        branches = schema.get(key)
        if isinstance(branches, list):
            found = [branch for branch in branches if isinstance(branch, dict)]
            if found:
                return found
    return []


def _object_members(
    schema: _Schema, root: dict[str, object], seen: frozenset[str]
) -> tuple[dict[str, object], list[str]]:
    """The properties and required names of an object, with its ``allOf`` members merged in."""
    properties: dict[str, object] = {}
    required: list[str] = []
    members: list[_Schema] = [schema]
    all_of = schema.get("allOf")
    if isinstance(all_of, list):
        for part in all_of:
            if not isinstance(part, dict):
                continue
            resolved, _ = _deref(part, root, seen)
            if resolved is not None:
                members.append(resolved)
    for member in members:
        declared = member.get("properties")
        if isinstance(declared, dict):
            for name, info in declared.items():
                properties.setdefault(str(name), info)
        names = member.get("required")
        if isinstance(names, list):
            required.extend(str(name) for name in names if str(name) not in required)
    return properties, required
