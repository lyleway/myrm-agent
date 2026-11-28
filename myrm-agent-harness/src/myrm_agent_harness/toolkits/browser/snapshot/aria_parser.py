"""Line parser for the browser's ARIA text (Layer 2).

[INPUT]
- toolkits.browser.snapshot.aria_types::AriaNode (POS: one line of the browser's ARIA text)
- toolkits.browser.snapshot.aria_roles::VALUE_ROLES (POS: roles whose inline text is a value, not a label)

[OUTPUT]
- parse_aria_text: the browser's `aria_snapshot(mode="ai")` text -> AriaNode tree
- iter_nodes: every node of such a tree, parents before children
- decode_scalar: the text of a YAML scalar as the browser wrote it (plain, double- or single-quoted)
- node_label: what recognises an element: its accessible name, else the text it shows

[POS]
Layer 2 of the ARIA snapshot pipeline. The text only looks like YAML: every scalar sits on one line and is a string,
so a YAML loader would turn `=` into an error and `yes`, `~`, `1_000` or a date into other values. The parser reads
one line at a time (indent, role, quoted name, `[attribute]` tokens, inline text; a key the browser had to
single-quote as a whole is unquoted first), never infers a type and never raises: a line of an unknown shape becomes
a `text` node carrying the line, so nothing the browser said is lost.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator

from .aria_roles import VALUE_ROLES
from .aria_types import AriaNode

_LINE_RE = re.compile(r"^(?P<indent> *)- (?P<body>.*)$")
_PROP_RE = re.compile(r"^/(?P<key>[\w-]+):(?: (?P<value>.*))?$")
_NODE_RE = re.compile(
    r'^(?P<role>[^\s"\[:]+)'
    r'(?: (?P<name>"(?:[^"\\]|\\.)*"))?'
    r"(?P<attrs>(?: \[[^\]]*\])*)"
    r"(?P<tail>:(?: (?P<text>.*))?)?$"
)
# A key that would not read as a plain YAML scalar (a name containing ": " for one) is written single-quoted as a whole,
# `'link "Q: A" [ref=e1]':`; inside the quotes a literal quote is doubled.
_QUOTED_KEY_RE = re.compile(r"^'(?P<key>(?:[^']|'')*)'(?P<tail>:(?: .*)?)?$")
_ATTR_RE = re.compile(r"\[([^\]]*)\]")
_ESCAPE_RE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)")
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "/": "/"}
# Past this length the text of a clickable region says what it contains, not what it is.
_LABEL_MAX_CHARS = 200


def decode_scalar(raw: str) -> str:
    """The string a YAML scalar spells: quotes removed and escapes resolved, never converted to another type."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        try:
            return str(json.loads(raw))
        except ValueError:
            return _ESCAPE_RE.sub(_unescape, raw[1:-1])
    if len(raw) >= 2 and raw[0] == "'" and raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    return raw


def _unescape(match: re.Match[str]) -> str:
    token = match.group(1)
    if token[0] in "xu" and len(token) > 1:
        return chr(int(token[1:], 16))
    return _SIMPLE_ESCAPES.get(token, token)


def _parse_box(value: str) -> tuple[int, int, int, int] | None:
    parts = value.split(",")
    if len(parts) != 4:
        return None
    try:
        x, y, width, height = (int(part) for part in parts)
    except ValueError:
        return None
    return x, y, width, height


def _unquote_key(body: str) -> str:
    """The line with a single-quoted key written out: `'link "Q: A" [ref=e1]': text` -> `link "Q: A" [ref=e1]: text`."""
    quoted = _QUOTED_KEY_RE.match(body)
    if quoted is None:
        return body
    return quoted["key"].replace("''", "'") + (quoted["tail"] or "")


def _parse_node(body: str, indent: int) -> AriaNode:
    matched = _NODE_RE.match(_unquote_key(body))
    if matched is None:
        return AriaNode(role="text", text_raw=body, indent=indent)

    ref: str | None = None
    box: tuple[int, int, int, int] | None = None
    attrs: list[str] = []
    for token in _ATTR_RE.findall(matched["attrs"]):
        if token.startswith("ref="):
            ref = token[4:]
        elif token.startswith("box=") and (parsed := _parse_box(token[4:])) is not None:
            box = parsed
        else:
            attrs.append(token)

    name = matched["name"]
    return AriaNode(
        role=matched["role"],
        name=decode_scalar(name) if name else "",
        ref=ref,
        attrs=tuple(attrs),
        box=box,
        text_raw=matched["text"],
        indent=indent,
    )


def parse_aria_text(text: str) -> list[AriaNode]:
    """Parse the browser's ARIA text into the list of its root nodes.

    ``- /url: …`` lines are properties of the node above them, not nodes. A line indented deeper than its
    predecessor allows is attached to the deepest node there is, so a malformed jump cannot drop it.
    """
    roots: list[AriaNode] = []
    ancestors: list[AriaNode] = []
    for line in text.splitlines():
        matched = _LINE_RE.match(line)
        if matched is None:
            continue
        depth = len(matched["indent"]) // 2
        body = matched["body"]
        del ancestors[depth:]

        prop = _PROP_RE.match(body)
        if prop is not None:
            if ancestors:
                ancestors[-1].props.append((prop["key"], prop["value"] or ""))
            continue

        node = _parse_node(body, depth)
        if ancestors:
            ancestors[-1].children.append(node)
        else:
            roots.append(node)
        ancestors.append(node)
    return roots


def node_label(node: AriaNode) -> str:
    """What recognises the element: its accessible name, else the text it shows, at most `_LABEL_MAX_CHARS` long.

    A clickable ``div`` has no accessible name yet reads "Delete account", and the approval gate, the diff and the
    diagnostics tell elements apart by that text. A descendant that has a name stands for its own content; the inline
    text of a value-bearing role is the user's input, never part of a label.
    """
    if node.name or node.role in VALUE_ROLES:
        return node.name
    parts: list[str] = []
    length = 0
    stack = [node]
    while stack and length < _LABEL_MAX_CHARS:
        current = stack.pop()
        if current is not node and current.name:
            text = current.name
        else:
            text = decode_scalar(current.text_raw) if current.text_raw and current.role not in VALUE_ROLES else ""
            stack.extend(reversed(current.children))
        if text := " ".join(text.split()):
            parts.append(text)
            length += len(text) + 1
    return " ".join(parts)[:_LABEL_MAX_CHARS]


def iter_nodes(nodes: Iterable[AriaNode]) -> Iterator[AriaNode]:
    """Every node of the trees, parents before children; children added or removed while a node is held are honoured."""
    stack = list(reversed(list(nodes)))
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))
