"""The Python value a PTC script receives for what an MCP tool returned.

[INPUT]
- core.security.detection.content_boundary::extract_wrapped_payload (POS: takes the security envelope off untrusted tool output)

[OUTPUT]
- parse_mcp_result: tuple/list/str/dict results of a tool call as the plain data its script works with.

[POS]
A tool call reaches the proxy as whatever the MCP client produced: a ``(content, artifact)`` tuple, a list of text
parts, an ``{"type": "text", "text": ...}`` block or a bare string. A script wants the data inside, so the envelope the
host wrapped around the text is removed and every string that holds JSON is parsed. Pure functions: no state, no I/O.
"""

from __future__ import annotations

import json

from myrm_agent_harness.core.security.detection.content_boundary import extract_wrapped_payload


def parse_mcp_result(raw_result: object) -> object:
    """Parse a tool's raw result into the data a script gets.

    The shapes it reads are a ``(content, artifact)`` tuple (only the content is used), a list of strings (parsed
    one by one, and joined and parsed once more when none of them is JSON alone), a text block dict, and a plain
    string.
    """
    content = raw_result[0] if isinstance(raw_result, tuple) and raw_result else raw_result

    if isinstance(content, list):
        parsed_items: list[object] = []
        for item in content:
            if isinstance(item, str):
                try:
                    parsed_items.append(json.loads(item))
                except (json.JSONDecodeError, ValueError):
                    parsed_items.append(item)
            else:
                parsed_items.append(item)

        if len(parsed_items) == 1:
            return _parse_final(parsed_items[0])

        if all(isinstance(item, str) for item in content):
            try:
                return _parse_final(json.loads("".join(content)))
            except (json.JSONDecodeError, ValueError):
                pass

        return [_parse_final(item) for item in parsed_items]

    if isinstance(content, str):
        try:
            return _parse_final(json.loads(content))
        except (json.JSONDecodeError, ValueError):
            return _normalize_ptc_value(content)

    return _parse_final(content)


def _parse_final(content: object) -> object:
    """The text of an MCP content block, with the host's envelope off and JSON parsed."""
    return _normalize_ptc_value(_extract_text_content(content))


def _normalize_ptc_value(value: object) -> object:
    """Unwrap the security envelope of a string and parse it as JSON when it is; lists are normalized item by item."""
    if isinstance(value, list):
        return [_normalize_ptc_value(item) for item in value]
    if not isinstance(value, str):
        return value
    unwrapped = extract_wrapped_payload(value)
    try:
        return json.loads(unwrapped)
    except (json.JSONDecodeError, ValueError):
        return unwrapped


def _extract_text_content(content: object) -> object:
    """The ``text`` of an ``{"type": "text", ...}`` block, parsed as JSON when it is; anything else unchanged."""
    if not isinstance(content, dict):
        return content

    if content.get("type") == "text" and "text" in content:
        text_value = content["text"]
        if isinstance(text_value, str):
            try:
                return json.loads(text_value)
            except (json.JSONDecodeError, ValueError):
                return text_value
        return text_value

    return content
