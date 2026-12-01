"""JSON Schema documentation for MCP tools: the L3 parameters section and the tool document template.

[INPUT]
- agent.skills.mcp.schema_signature::render_type, render_shape, is_nullable, required_names, is_printable_name (POS: the type, shape and schema facts of one parameter as the signature reads them)
- agent.skills.mcp.schema_examples::declared_examples (POS: the real, size-capped examples of a parameter)

[OUTPUT]
- TOOL_DOC_TEMPLATE: the L3 tool document template
- build_params_section: the full parameters section of one tool, with the fields of its objects and the items of its arrays
- extract_schema_constraints: constraint lines of one parameter
- normalize_input_schema: a tool inputSchema (dict or Pydantic model) as a JSON Schema dict
- NESTED_FIELDS_MAX_BYTES: what the nested field lines of one document may add

[POS]
Extracts and renders JSON Schema constraints as markdown for correct MCP arguments. A model can only pass a field
it can read, so object fields and array item fields are listed down to ``SHAPE_MAX_DEPTH`` levels; a document that
would outgrow ``NESTED_FIELDS_MAX_BYTES`` says so instead of cutting a line in half.
"""

from __future__ import annotations

from myrm_agent_harness.agent.skills.mcp.schema_examples import declared_examples
from myrm_agent_harness.agent.skills.mcp.schema_signature import (
    SHAPE_MAX_DEPTH,
    is_nullable,
    is_printable_name,
    render_shape,
    render_type,
    required_names,
)

type JsonDict = dict[str, object]

NESTED_FIELDS_MAX_BYTES = 2_048
"""Bytes the nested field lines of one tool document may add; past it the remaining fields are named as unlisted."""

FIELD_DESCRIPTION_CHARS = 120
"""Characters of a nested field's description; the full text stays with the server."""

FIELD_ENUM_MAX = 8
"""Allowed values listed for a nested field; the rest are marked with an ellipsis."""

FIELD_VALUE_MAX_CHARS = 40
"""Longest single allowed value or example shown for a nested field."""

TOOL_DOC_TEMPLATE = """# {tool_name}

## Description

{tool_desc}

{params_section}

{returns_section}

{call_example_section}
"""

_CONSTRAINT_RENDERERS: list[tuple[str, str]] = [
    ("pattern", "Pattern (regex)"),
    ("format", "Format"),
    ("default", "Default"),
    ("minimum", "Minimum"),
    ("maximum", "Maximum"),
    ("exclusiveMinimum", "Exclusive minimum"),
    ("exclusiveMaximum", "Exclusive maximum"),
    ("minLength", "Min length"),
    ("maxLength", "Max length"),
    ("minItems", "Min items"),
    ("maxItems", "Max items"),
]


class _NestedBudget:
    """The bytes of nested field lines one document may still add."""

    def __init__(self) -> None:
        self.remaining = NESTED_FIELDS_MAX_BYTES
        self.exhausted = False

    def take(self, line: str) -> bool:
        cost = len(line.encode("utf-8")) + 1
        if self.exhausted or cost > self.remaining:
            self.exhausted = True
            return False
        self.remaining -= cost
        return True


def _brief(value: object, limit: int) -> str:
    """One line of at most ``limit`` characters, cut at a space when there is one."""
    if not isinstance(value, str):
        return ""
    flat = " ".join(value.split())
    if len(flat) <= limit:
        return flat
    head = flat[:limit]
    cut = head.rfind(" ")
    return f"{head[: cut if cut > limit // 2 else limit].rstrip()}…"


def _values(items: list[object]) -> str:
    return ", ".join(f"`{_brief(str(value), FIELD_VALUE_MAX_CHARS)}`" for value in items)


def _owner(info: JsonDict) -> tuple[str, JsonDict] | None:
    """The object schema whose fields to list: the parameter itself, or the items of an array parameter."""
    declared = render_type(info)
    if declared == "object" and isinstance(info.get("properties"), dict):
        return "Fields", info
    items = info.get("items")
    if (
        declared == "array"
        and isinstance(items, dict)
        and render_type(items) == "object"
        and isinstance(items.get("properties"), dict)
    ):
        return "Item fields", items
    return None


def _field_line(name: str, info: JsonDict, *, required: bool, depth: int, cut_below: bool) -> str:
    kind = render_shape(info, 1)
    if is_nullable(info) and kind != "any":
        kind = f"{kind}|null"
    line = f"{'  ' * depth}- `{name}` (`{kind}`, {'required' if required else 'optional'})"
    notes = [_brief(info.get("description"), FIELD_DESCRIPTION_CHARS).rstrip(".")]  # notes are joined by "; "
    enum_values = info.get("enum")
    if isinstance(enum_values, list) and enum_values:
        shown = _values(enum_values[:FIELD_ENUM_MAX])
        notes.append(f"allowed: {shown}{', …' if len(enum_values) > FIELD_ENUM_MAX else ''}")
    fmt = info.get("format")
    if isinstance(fmt, str) and fmt:
        notes.append(f"format: `{_brief(fmt, FIELD_VALUE_MAX_CHARS)}`")
    if examples := declared_examples(info, limit=1):
        notes.append(f"example: {_values(examples)}")
    if cut_below:
        notes.append("deeper fields not listed")
    text = "; ".join(note for note in notes if note)
    return f"{line} — {text}" if text else line


def _nested_lines(info: JsonDict, depth: int, budget: _NestedBudget) -> list[str]:
    """The field bullets of an object parameter (or of the objects an array parameter holds), recursively."""
    owner = _owner(info)
    if owner is None or depth > SHAPE_MAX_DEPTH:
        return []
    label, schema = owner
    properties = schema["properties"]
    if not isinstance(properties, dict):
        return []
    required = required_names(schema)
    body: list[str] = []
    for name, child in properties.items():
        if not is_printable_name(name) or not isinstance(child, dict):
            continue
        line = _field_line(
            name,
            child,
            required=name in required,
            depth=depth,
            cut_below=depth == SHAPE_MAX_DEPTH and _owner(child) is not None,
        )
        if not budget.take(line):
            break
        body.append(line)
        body.extend(_nested_lines(child, depth + 1, budget))
    return [f"- **{label}**:", *body] if depth == 1 and body else body


def build_params_section(input_schema: JsonDict) -> str:
    """Build parameters documentation section with full JSON Schema constraints.

    Third-party servers send malformed schemas (``properties`` as a list, ``required``
    as a bare string); documenting them must never raise, because this runs on the
    Level-3 read path the model triggers mid-task.
    """
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    if not isinstance(properties, dict) or not properties:
        return "## Parameters\n\nNo parameters required."

    required = required_names(input_schema)
    budget = _NestedBudget()

    lines = ["## Parameters\n"]
    for param_name, param_info in properties.items():
        if not isinstance(param_info, dict):
            continue
        param_desc = param_info.get("description", "No description")
        required_tag = " **(required)**" if param_name in required else " (optional)"
        lines.append(f"### {param_name}{required_tag}")
        lines.append(f"- **Type**: `{render_type(param_info, keep_null=True)}`")
        lines.append(f"- **Description**: {param_desc}")
        lines.extend(extract_schema_constraints(param_info))
        lines.extend(_nested_lines(param_info, 1, budget))
        lines.append("")

    if budget.exhausted:
        lines.append("More nested fields exist than are listed above; the server validates the rest.\n")
    return "\n".join(lines)


def extract_schema_constraints(param_info: JsonDict) -> list[str]:
    """Extract JSON Schema constraint fields as documentation lines.

    Handles: pattern, enum, default, format, min/max, length, items, examples.
    """
    lines: list[str] = []

    for key, label in _CONSTRAINT_RENDERERS:
        value = param_info.get(key)
        if value is not None:
            lines.append(f"- **{label}**: `{value}`")

    enum_values = param_info.get("enum")
    if enum_values and isinstance(enum_values, list):
        formatted = ", ".join(f"`{v}`" for v in enum_values)
        lines.append(f"- **Allowed values**: {formatted}")

    if examples := declared_examples(param_info):
        lines.append(f"- **Examples**: {', '.join(f'`{v}`' for v in examples)}")

    items = param_info.get("items")
    if isinstance(items, dict):
        item_type = items.get("type", "any")
        item_enum = items.get("enum")
        if item_enum and isinstance(item_enum, list):
            formatted = ", ".join(f"`{v}`" for v in item_enum)
            lines.append(f"- **Item type**: `{item_type}` (allowed: {formatted})")
        else:
            lines.append(f"- **Item type**: `{item_type}`")

    return lines


def normalize_input_schema(raw: object) -> JsonDict:
    """Normalize MCP tool inputSchema (dict or Pydantic model) to JSON Schema dict."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    model_json_schema = getattr(raw, "model_json_schema", None)
    if callable(model_json_schema):
        result = model_json_schema()
        if isinstance(result, dict):
            return result
    return {}
