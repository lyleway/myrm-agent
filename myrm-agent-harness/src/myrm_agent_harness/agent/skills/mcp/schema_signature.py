"""Compact tool signatures: the parameter list of one tool as a single line for the L2 SKILL.md body.

[INPUT]
- JSON Schema input schemas of MCP tools (dictionaries, no module dependency)

[OUTPUT]
- render_type / render_constraint: the type and the inline constraint of one parameter
- render_shape: the type of one parameter with the fields of its objects and the items of its arrays
- render_signature: ``name(*, param:type, optional?:type~constraint)`` for one tool, at three levels of detail
- required_names / is_nullable / is_printable_name: schema facts the L3 document shares with the signature
- ENUM_INLINE_MAX_CHARS / PATTERN_INLINE_MAX_CHARS / FORMAT_INLINE_MAX_CHARS / SHAPE_MAX_DEPTH: how much stays inline

[POS]
The L2 rendering of an input schema. The L3 document and the call example reuse its type rendering so one parameter
reads the same everywhere. A property name is data from an external server and a key the model must write exactly, so
it is printed as it is, but only inside a nested shape and only when it cannot carry prose.
"""

from __future__ import annotations

import re
from typing import Literal

type JsonDict = dict[str, object]
type SignatureDetail = Literal["full", "required", "names"]

ENUM_INLINE_MAX_CHARS = 28
"""Longest rendered enum list inlined into a signature; longer sets stay in the doc."""

PATTERN_INLINE_MAX_CHARS = 20
"""Longest regex inlined into a signature; longer patterns stay in the doc."""

FORMAT_INLINE_MAX_CHARS = 12
"""Longest ``format`` (``date-time``) inlined into a signature."""

SHAPE_MAX_DEPTH = 3
"""Levels of nested objects and arrays a signature shows; deeper levels stay in the doc."""

SHAPE_MAX_CHARS = 200
"""Longest nested shape of one parameter; a longer one is shown with fewer levels, then as the bare type."""

_PRINTABLE_NAME = re.compile(r"[\w.$:@/\-\[\]]{1,64}\Z")
_FORMAT_NAME = re.compile(r"[\w\-]+\Z")


def is_printable_name(name: object) -> bool:
    """Whether a property name is short and carries no whitespace, so printing it cannot smuggle prose."""
    return isinstance(name, str) and _PRINTABLE_NAME.match(name) is not None


def required_names(schema: JsonDict) -> set[str]:
    """The names a schema's ``required`` lists; anything but a list of strings from a third-party server is ignored."""
    required = schema.get("required")
    return {name for name in required if isinstance(name, str)} if isinstance(required, list) else set()


def is_nullable(info: JsonDict) -> bool:
    """Whether a parameter may be sent as ``null`` (OpenAPI ``nullable``, a ``null`` type, or a ``null`` branch)."""
    if info.get("nullable") is True:
        return True
    declared = info.get("type")
    if isinstance(declared, list) and "null" in declared:
        return True
    for key in ("anyOf", "oneOf"):
        branches = info.get(key)
        if isinstance(branches, list) and any(isinstance(b, dict) and b.get("type") == "null" for b in branches):
            return True
    return False


def _declared_type(info: JsonDict) -> str:
    declared = info.get("type")
    if isinstance(declared, str):
        return declared
    if isinstance(declared, list):
        non_null = [str(item) for item in declared if item != "null"]
        return "|".join(non_null) if non_null else "any"
    for key in ("anyOf", "oneOf"):
        branches = info.get(key)
        if not isinstance(branches, list):
            continue
        names: list[str] = []
        for branch in branches:
            if not isinstance(branch, dict):
                continue
            branch_type = branch.get("type")
            if isinstance(branch_type, str) and branch_type != "null" and branch_type not in names:
                names.append(branch_type)
            elif "items" in branch and "array" not in names:
                names.append("array")
        if names:
            return "|".join(names)
    return "string" if "enum" in info else "any"


def render_type(info: JsonDict, *, keep_null: bool = False) -> str:
    """Render a JSON Schema property type as a compact signature type; ``keep_null`` appends ``|null`` when allowed."""
    declared = _declared_type(info)
    return f"{declared}|null" if keep_null and declared != "any" and is_nullable(info) else declared


def render_constraint(info: JsonDict) -> str:
    """Render an enum, a regex or a format when it fits inline, in that order of preference."""
    enum_values = info.get("enum")
    if isinstance(enum_values, list) and enum_values:
        rendered = "|".join(str(value) for value in enum_values)
        if 0 < len(rendered) <= ENUM_INLINE_MAX_CHARS:
            return f"={rendered}"
    pattern = info.get("pattern")
    if isinstance(pattern, str) and 0 < len(pattern) <= PATTERN_INLINE_MAX_CHARS:
        return f"~{pattern}"
    fmt = info.get("format")
    if isinstance(fmt, str) and len(fmt) <= FORMAT_INLINE_MAX_CHARS and _FORMAT_NAME.match(fmt):
        return f"({fmt})"
    return ""


def object_fields(info: JsonDict) -> dict[str, JsonDict] | None:
    """The properties of an object schema, or ``None`` when it has none or one of them cannot be printed."""
    properties = info.get("properties")
    if not isinstance(properties, dict) or not properties:
        return None
    if not all(is_printable_name(name) and isinstance(child, dict) for name, child in properties.items()):
        return None
    return {str(name): child for name, child in properties.items() if isinstance(child, dict)}


def render_shape(info: JsonDict, max_depth: int = SHAPE_MAX_DEPTH) -> str:
    """The type of a parameter with the fields of its objects and the items of its arrays, ``max_depth`` levels deep.

    Uses the syntax of the return type (``object{a:string,b?:integer}``, ``array<string>``) so the same
    notation describes what goes in and what comes out.
    """
    declared = render_type(info)
    if max_depth <= 0:
        return declared
    if declared == "object" and (fields := object_fields(info)) is not None:
        required = required_names(info)
        parts = [
            f"{name}{'' if name in required else '?'}:{render_shape(child, max_depth - 1)}{render_constraint(child)}"
            for name, child in fields.items()
        ]
        return "object{" + ",".join(parts) + "}"
    if declared == "array" and isinstance(items := info.get("items"), dict):
        return f"array<{render_shape(items, max_depth - 1)}{render_constraint(items)}>"
    return declared


def _fitted_shape(info: JsonDict) -> str:
    """The deepest shape that stays within ``SHAPE_MAX_CHARS``; the bare type when even one level is too long."""
    for depth in range(SHAPE_MAX_DEPTH, 0, -1):
        shape = render_shape(info, depth)
        if len(shape) <= SHAPE_MAX_CHARS:
            return shape
    return render_type(info)


def _parameter(name: str, info: JsonDict, *, optional: bool, detail: SignatureDetail, nested: bool) -> str:
    if detail == "names":
        return name
    declared = _fitted_shape(info) if nested else render_type(info)
    if not optional and declared != "any" and is_nullable(info):
        declared = f"{declared}|null"  # required but may be null: the type alone would read "never null"
    return f"{name}{'?' if optional else ''}:{declared}{render_constraint(info)}"


def render_signature(
    func_name: str, input_schema: JsonDict, *, detail: SignatureDetail = "full", nested: bool = True
) -> str:
    """Render ``name(*, param:type, optional?:type~constraint)`` for one tool.

    The ``*`` matches the runtime proxy's keyword-only ``__call__``: a model that
    copies a signature with positional arguments would fail at invoke time.
    Required parameters come first so a long optional tail cannot bury them; both
    groups keep the schema's (canonicalised) order for a deterministic prompt.

    ``detail`` is the rung of the L2 budget ladder: ``full`` lists every parameter, ``required`` replaces
    the optionals by ``…`` so the model knows they exist and can read the tool doc for them, ``names``
    lists the required parameters without types. ``nested=False`` drops the fields of objects and the
    items of arrays, which a line that would outgrow its budget does.

    A schema that declares properties but none of them renderable echoes ``(…)``
    rather than ``()``: an empty signature would read as a zero-argument tool and
    send the model to a call the server then rejects.
    """
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    if not isinstance(properties, dict) or not properties:
        return f"{func_name}()"
    required = required_names(input_schema)
    params: list[tuple[bool, str]] = []
    omitted = False
    for name, info in properties.items():
        if not isinstance(info, dict):
            continue
        is_optional = name not in required
        if detail != "full" and is_optional:
            omitted = True
            continue
        params.append((is_optional, _parameter(name, info, optional=is_optional, detail=detail, nested=nested)))
    if omitted:
        params.append((True, "…"))
    if not params:
        return f"{func_name}(…)"
    params.sort(key=lambda item: (item[0], item[1]))
    # MCP runtime proxies accept **kwargs only; the bare ``*`` makes that contract
    # visible before the model writes a positional call that would fail at invoke time.
    return f"{func_name}(*, {', '.join(text for _, text in params)})"
