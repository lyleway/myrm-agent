"""ARIA role classification for snapshot scopes.

[INPUT]
(none)

[OUTPUT]
- CURSOR_POINTER_ATTR: the attribute the browser puts on elements that show a pointer cursor
- VALUE_ROLES: the roles whose inline text is the user's input or current value, not a label
- node_category: interactive / content / structural class of a node
- in_scope: whether a node is addressable under a snapshot scope
- is_interactive: shorthand for the interactive class

[POS]
Single place that decides which nodes a snapshot scope hands refs to. The browser gives every element a ref; the scope
decides which of them the model may address, so the class of a node must be the same wherever it is asked (scope
filtering, blocking-layer marking).
"""

from __future__ import annotations

CURSOR_POINTER_ATTR = "cursor=pointer"

VALUE_ROLES = frozenset({"textbox", "searchbox", "combobox", "spinbutton", "slider"})

_INTERACTIVE_ROLES = frozenset(
    {
        "button",
        "checkbox",
        "combobox",
        "link",
        "listbox",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "option",
        "radio",
        "searchbox",
        "slider",
        "spinbutton",
        "switch",
        "tab",
        "textbox",
        "treeitem",
    }
)

_CONTENT_ROLES = frozenset(
    {
        "heading",
        "article",
        "section",
        "region",
        "main",
        "navigation",
        "banner",
        "contentinfo",
        "complementary",
        "cell",
        "gridcell",
        "columnheader",
        "rowheader",
        "listitem",
        "img",
        "figure",
        "term",
        "definition",
        "blockquote",
        "code",
        "note",
    }
)

_SCOPES_BY_CATEGORY = {
    "interactive": frozenset({"interactive", "content", "full"}),
    "content": frozenset({"content-only", "content", "full"}),
    "structural": frozenset({"full"}),
}


def node_category(role: str, attrs: tuple[str, ...]) -> str:
    """Class of a node: ``interactive``, ``content`` or ``structural``.

    An element the browser reports with a pointer cursor is clickable whatever its role says (an icon in a plain
    ``div``), so it counts as interactive.
    """
    if role in _INTERACTIVE_ROLES or CURSOR_POINTER_ATTR in attrs:
        return "interactive"
    return "content" if role in _CONTENT_ROLES else "structural"


def is_interactive(role: str, attrs: tuple[str, ...]) -> bool:
    return node_category(role, attrs) == "interactive"


def in_scope(role: str, attrs: tuple[str, ...], scope: str) -> bool:
    """Whether a node of this role is addressable under ``scope`` (unknown scopes mean ``interactive``)."""
    allowed = _SCOPES_BY_CATEGORY[node_category(role, attrs)]
    return (
        scope in allowed if scope in {"interactive", "content", "content-only", "full"} else is_interactive(role, attrs)
    )
