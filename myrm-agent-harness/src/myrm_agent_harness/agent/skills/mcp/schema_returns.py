"""Return shapes of an MCP tool: the outputSchema as a compact type and the L3 Returns section.

[INPUT]
- MCP outputSchema dictionaries (no module dependency)

[OUTPUT]
- render_output_type: a compact recursive Python-like type; output names are untrusted and sanitized
- build_returns_section: the L3 Returns section, with the safe fallback when no usable outputSchema exists

[POS]
The output half of the schema documents. Field names come from external servers, so they are data and never prose.
"""

from __future__ import annotations

import re

MAX_OUTPUT_FIELD_NAME_CHARS = 64
"""Upper bound for a rendered output field name."""

_OUTPUT_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _safe_output_field_name(name: object, used: set[str]) -> str:
    """Return a prompt-safe identifier for an untrusted output field name.

    MCP servers are external processes. Their outputSchema property names are
    data, not instructions; rendering arbitrary prose lets a malicious schema
    inject into L2/L3. Valid identifiers are preserved; anything else becomes a
    neutral placeholder rather than a cleaned-up copy of the attacker's text.
    """
    raw = str(name)
    if _OUTPUT_IDENTIFIER.match(raw) and len(raw) <= MAX_OUTPUT_FIELD_NAME_CHARS:
        candidate = raw
    else:
        candidate = f"field_{len(used) + 1}"
    counter = 2
    while candidate in used:
        candidate = f"field_{counter}"[:MAX_OUTPUT_FIELD_NAME_CHARS]
        counter += 1
    used.add(candidate)
    return candidate


def render_output_type(
    schema: object,
    *,
    defs: dict[str, object] | None = None,
    _seen: set[str] | None = None,
    _depth: int = 0,
) -> str:
    """Render a compact, recursive Python-like type for an MCP outputSchema.

    Object fields are expanded until they reach primitive types. Recursive ``$ref``
    cycles and malformed schema fragments degrade to ``?`` instead of inventing a
    shape. This is deliberately a type string, not a second JSON Schema dump: the
    full schema remains available in L3, while L2 only needs enough shape to decide
    how to consume the value.
    """
    if not isinstance(schema, dict) or _depth > 32:
        return "?"

    defs = defs or schema.get("$defs") or schema.get("definitions") or {}
    seen = _seen or set()

    ref = schema.get("$ref")
    if isinstance(ref, str):
        key = ref.split("/")[-1]
        if key in seen or not isinstance(defs, dict) or key not in defs:
            return "?"
        return render_output_type(defs[key], defs=defs, _seen=seen | {key}, _depth=_depth + 1)

    for union_key in ("anyOf", "oneOf"):
        branches = schema.get(union_key)
        if isinstance(branches, list) and branches:
            rendered = [render_output_type(branch, defs=defs, _seen=seen, _depth=_depth + 1) for branch in branches]
            return "|".join(dict.fromkeys(part for part in rendered if part))

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        rendered = [
            render_output_type({**schema, "type": item}, defs=defs, _seen=seen, _depth=_depth + 1)
            for item in schema_type
        ]
        return "|".join(dict.fromkeys(part for part in rendered if part))

    if schema_type == "array":
        return f"array<{render_output_type(schema.get('items', {}), defs=defs, _seen=seen, _depth=_depth + 1)}>"

    if schema_type == "object" or "properties" in schema:
        properties = schema.get("properties")
        if not isinstance(properties, dict) or not properties:
            return "object"
        required = schema.get("required")
        required_names = set(required) if isinstance(required, list) else set()
        parts: list[str] = []
        used_names: set[str] = set()
        for name, info in properties.items():
            marker = "" if name in required_names else "?"
            safe_name = _safe_output_field_name(name, used_names)
            parts.append(f"{safe_name}{marker}:{render_output_type(info, defs=defs, _seen=seen, _depth=_depth + 1)}")
        return "object{" + ",".join(parts) + "}"

    if schema_type in ("string", "integer", "number", "boolean", "null"):
        return str(schema_type)
    return "?"


def build_returns_section(output_schema: object) -> str:
    """Render the L3 Returns section from an MCP outputSchema, or the safe fallback."""
    if isinstance(output_schema, dict) and output_schema:
        rendered = render_output_type(
            output_schema, defs=output_schema.get("$defs") or output_schema.get("definitions")
        )
        if rendered != "?":
            return (
                "## Returns\n\n"
                "```python\n"
                f"{rendered}\n"
                "```\n\n"
                "Returns a parsed Python object, NOT a JSON string. Do NOT call `json.loads()`; "
                "the actual result is authoritative if a server returns a variant."
            )
    return (
        "## Returns\n\n"
        "Returns a **parsed Python object** (dict, list, str, int, etc.), NOT a JSON string.\n"
        "Do NOT call `json.loads()` on the result. Only access fields explicitly documented above; "
        "if the return structure is not specified, print the real value as `[OBSERVATION]` "
        "and continue in the same block, and never index a field you have not seen documented or printed. "
        "Split only when later arguments cannot be built without seeing the result."
    )
