"""Call examples of an MCP tool: a minimal call built from the examples and defaults its schema declares.

[INPUT]
- agent.skills.mcp.schema_signature::render_type, required_names (POS: the type and the required names of a schema as the signature reads them)

[OUTPUT]
- declared_examples: the real example values a parameter declares, without nulls and without literals over the cap
- build_call_example / build_call_example_section: minimal calls, emitted only for real examples
- EXAMPLE_LITERAL_MAX_BYTES: the longest example literal a document shows

[POS]
A call example is shown only when a required parameter carries a real example or default; placeholders alone would be
a fake call the model copies. An example longer than the cap is dropped whole: a cut literal would be a wrong value.
"""

from __future__ import annotations

import json
import keyword
import re

from myrm_agent_harness.agent.skills.mcp.schema_signature import render_type, required_names

type JsonDict = dict[str, object]

EXAMPLE_LITERAL_MAX_BYTES = 300
"""Longest example literal (UTF-8 bytes) a document shows; a longer one is dropped, never cut."""

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _can_be_keyword_argument(name: str) -> bool:
    """Whether ``name=value`` is a valid keyword argument: an identifier that is not a Python keyword (``from``)."""
    return _IDENTIFIER.match(name) is not None and not keyword.iskeyword(name)


_MISSING = object()


def declared_examples(info: JsonDict, *, limit: int = 5) -> list[object]:
    """The real examples of a parameter: its ``examples`` first, then the OpenAPI-style singular ``example``.

    ``None`` is not an example, and a value whose literal is longer than ``EXAMPLE_LITERAL_MAX_BYTES``
    is dropped whole.
    """
    candidates: list[object] = []
    examples = info.get("examples")
    if isinstance(examples, list):
        candidates.extend(examples)
    if "example" in info:
        candidates.append(info["example"])
    found: list[object] = []
    for value in candidates:
        if value is None or len(str(value).encode("utf-8")) > EXAMPLE_LITERAL_MAX_BYTES or value in found:
            continue
        found.append(value)
        if len(found) == limit:
            break
    return found


def _concrete_value(info: JsonDict) -> object:
    """Return a real example/default value, or ``_MISSING`` when only nulls exist."""
    for value in declared_examples(info, limit=1):
        return value
    default = info.get("default")
    if "default" in info and default is not None:
        return default
    return _MISSING


def _render_value(info: JsonDict, ptype: str) -> str:
    """Render a concrete example/default value for a parameter, or a typed placeholder."""
    example = _concrete_value(info)
    if example is not _MISSING:
        return json.dumps(example, ensure_ascii=False) if isinstance(example, str) else str(example)
    if ptype == "string":
        return '"..."'
    if ptype in ("integer", "number"):
        return "0"
    if ptype == "boolean":
        return "True"
    return "..."


def build_call_example(input_schema: JsonDict) -> str:
    """Build a minimal call example string from required parameters.

    Flattened schemas use dot-path names (``config.timeout``), and some parameters are named like a
    Python keyword (``from``); neither is a valid keyword argument, so those examples switch to a
    ``**{...}`` dict splat. Emitting ``from=...`` directly would be a SyntaxError the model would copy.

    A string value is written as a JSON string, which is also a valid Python literal, so an example that
    contains a quote or a backslash cannot break the call the model copies.

    A malformed ``properties``/``required`` from a third-party server yields an empty
    example instead of raising on the Level-3 read path.
    """
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    if not isinstance(properties, dict) or not properties:
        return ""

    required = required_names(input_schema)

    names: list[str] = []
    values: list[str] = []
    for name, info in properties.items():
        if name not in required or not isinstance(info, dict):
            continue
        ptype = render_type(info)
        names.append(name)
        values.append(_render_value(info, ptype))

    if not names:
        return ""
    if all(_can_be_keyword_argument(name) for name in names):
        return ", ".join(f"{name}={value}" for name, value in zip(names, values, strict=True))
    pairs = ", ".join(
        f"{json.dumps(name, ensure_ascii=False)}: {value}" for name, value in zip(names, values, strict=True)
    )
    return f"**{{{pairs}}}"


def _has_examples(input_schema: JsonDict) -> bool:
    """Return True when a required parameter carries a concrete example/default.

    Without either, a generated call example can only contain placeholders such as
    ``"..."``. Those placeholders are not executable and add no domain knowledge, so
    the L3 example section is omitted instead of presenting a fake call. Optional
    defaults do not help: the example only renders required parameters.
    """
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    if not isinstance(properties, dict):
        return False
    required = required_names(input_schema)
    return any(
        name in required and isinstance(info, dict) and _concrete_value(info) is not _MISSING
        for name, info in properties.items()
    )


def build_call_example_section(skill_name: str, tool_name: str, input_schema: JsonDict) -> str:
    """Render the L3 import/call example only when the schema has a real example."""
    if not _has_examples(input_schema):
        return ""
    call_example = build_call_example(input_schema)
    if not call_example:
        return ""
    return (
        "## Import & Call Example\n\n"
        "```python\n"
        f"from skills.{skill_name} import {tool_name}\n\n"
        f"result = await {tool_name}({call_example})\n"
        "print(result)\n"
        "```"
    )
