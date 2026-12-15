"""Options and pure DOM helpers for HTML-to-Markdown conversion.

[INPUT]
- bs4::Tag (POS: Parsed HTML DOM node)
- web_fetch.processing.markdown_table::TableRow (POS: Markdown table layout for converted HTML tables)

[OUTPUT]
- ConvertOptions: conversion parameters for ``HTML2Markdown``
- BLOCK_TAGS: block-level HTML tag names
- MAX_COLSPAN, MAX_ROWSPAN: the largest ``colspan`` / ``rowspan`` a table cell may ask for
- parse_ol_start: parses ``<ol start>`` per HTML signed integer rules
- parse_span: reads a cell's ``colspan`` / ``rowspan`` as a browser does
- resolve_url: resolves relative URLs against a base URL
- tables_with_rows: iterative bottom-up set of ``<table>`` ids containing a ``<tr>`` descendant
- read_table_rows: the rows of a table, nested tables' rows included, as converted cells with their spans and row groups
- is_hidden_dom_element: detects non-visible DOM elements (hidden/aria-hidden/input[hidden]/inline display:none or visibility:hidden)
- strip_non_visible_elements: iteratively removes non-visible elements and their subtrees from a DOM tree

[POS]
Shared configuration and pure helper functions for ``HTML2Markdown``.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field

from bs4 import Tag

from .markdown_table import TableRow


@dataclass
class ConvertOptions:
    """Conversion parameters for ``HTML2Markdown``."""

    body_width: int = 0
    ignore_emphasis: bool = False
    ignore_links: bool = False
    ignore_images: bool = False
    protect_links: bool = False
    single_line_break: bool = False
    mark_code: bool = False
    escape_snob: bool = False
    skip_internal_links: bool = True
    ignore_mailto_links: bool = True
    escape_backslash: bool = False
    escape_dot: bool = False
    escape_plus: bool = False
    escape_dash: bool = False
    include_sup_sub: bool = False
    preserve_tags: set[str] = field(default_factory=set)
    handle_code_in_pre: bool = False


BLOCK_TAGS: frozenset[str] = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "details",
        "dialog",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hgroup",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    }
)

# HTML spec rules for parsing signed integers on <ol start>: optional whitespace, optional sign, contiguous ASCII digits.
_OL_START_RE = re.compile(r"^\s*([+-]?[0-9]+)")


def parse_ol_start(raw: object) -> int:
    """Parse ``<ol start>`` per HTML signed integer rules, defaulting to 1."""
    if raw is None:
        return 1
    match = _OL_START_RE.match(str(raw))
    return int(match.group(1)) if match else 1


# The most a browser lets a cell span: ``colspan`` is clamped to 1..1000, ``rowspan`` to 65534 rows at most.
MAX_COLSPAN = 1000
MAX_ROWSPAN = 65534
# HTML spec rules for parsing non-negative integers: optional whitespace and plus sign, then ASCII digits, and whatever
# follows is ignored. Leading zeros are skipped and at most 7 digits are read (a number that long is above both limits),
# so a page-sized run of digits is never turned into an integer.
_SPAN_RE = re.compile(r"[ \t\n\f\r]*\+?0*([0-9]{1,7})")


def parse_span(raw: object, ceiling: int) -> int:
    """Return the number of columns or rows a ``colspan``/``rowspan`` value asks for, read as a browser reads it.

    The leading integer counts (``"2px"`` is 2); no integer, a negative number and 0 all mean 1; anything above
    *ceiling* is cut to it. ``rowspan="0"`` would stretch a browser's cell to the end of its row group; it counts as 1.
    """
    if raw is None:
        return 1
    match = _SPAN_RE.match(str(raw))
    if match is None:
        return 1
    return min(max(int(match.group(1)), 1), ceiling)


def resolve_url(base: str, url: str) -> str:
    """Resolve relative *url* against *base*, preserving absolute and special schemes."""
    if not url or url.startswith(("http://", "https://", "mailto:", "data:", "//")):
        return url
    if not base:
        return url
    return urllib.parse.urljoin(base, url)


def tables_with_rows(root: Tag) -> set[int]:
    """Return ``id(table)`` for every ``<table>`` below *root* that has a ``<tr>`` descendant.

    Single iterative bottom-up pass: avoids O(depth^2) repeated subtree scans on nested tables.
    """
    order: list[Tag] = []
    stack: list[Tag] = [root]
    while stack:
        current = stack.pop()
        order.append(current)
        for child in current.children:
            if isinstance(child, Tag):
                stack.append(child)

    has_tr: set[int] = set()
    tables_with_tr: set[int] = set()
    for node in reversed(order):
        node_has_tr = node.name == "tr" or any(
            isinstance(child, Tag) and id(child) in has_tr for child in node.children
        )
        if node_has_tr:
            node_id = id(node)
            has_tr.add(node_id)
            if node.name == "table":
                tables_with_tr.add(node_id)
    return tables_with_tr


_ROW_GROUP_TAGS: frozenset[str] = frozenset({"thead", "tbody", "tfoot"})


def _table_rows(table: Tag) -> list[tuple[Tag, int | None]]:
    """Return every ``<tr>`` below *table* in document order with the id of the row group it is laid out in.

    The group is the innermost ``thead``/``tbody``/``tfoot`` around the row, or *table* itself when the row sits in none
    (a browser wraps such rows in an implicit ``tbody``). A row of a nested table gets ``None``. The (table, group) of
    every node passed on the way up is remembered, so a row buried in never-closed ``<td>``/``<tr>`` chains costs one
    step rather than its depth.
    """
    placed: dict[int, tuple[Tag, Tag]] = {id(table): (table, table)}
    rows: list[tuple[Tag, int | None]] = []
    for tr in table.find_all("tr"):
        if not isinstance(tr, Tag):
            continue
        # ``table`` is an ancestor of every row, so the walk always ends at a node that is already placed.
        owner, group = table, table
        passed: list[Tag] = []
        for ancestor in tr.parents:
            if id(ancestor) in placed:
                owner, group = placed[id(ancestor)]
                break
            passed.append(ancestor)
        for ancestor in reversed(passed):
            if ancestor.name == "table":
                owner = group = ancestor
            elif ancestor.name in _ROW_GROUP_TAGS:
                group = ancestor
            placed[id(ancestor)] = (owner, group)
        placed[id(tr)] = (owner, group)
        rows.append((tr, id(group) if owner is table else None))
    return rows


def read_table_rows(table: Tag, convert_cell: Callable[[Tag], str]) -> list[TableRow]:
    """Read the rows of *table*, the rows of its nested tables included, as cells converted by *convert_cell*.

    Only the ``td``/``th`` children of a row are cells; the ones that span more than a single column or row are noted
    in the row's ``spans``. A row without cells is kept because a ``rowspan`` still counts it.
    """
    rows: list[TableRow] = []
    for tr, group in _table_rows(table):
        cells: list[str] = []
        spans: dict[int, tuple[int, int]] = {}
        for cell in tr.children:
            if not isinstance(cell, Tag) or cell.name not in ("td", "th"):
                continue
            attrs = cell.attrs
            # Most cells carry no span attribute, so look before parsing.
            if "colspan" in attrs or "rowspan" in attrs:
                colspan = parse_span(attrs.get("colspan"), MAX_COLSPAN)
                rowspan = parse_span(attrs.get("rowspan"), MAX_ROWSPAN)
                if colspan > 1 or rowspan > 1:
                    spans[len(cells)] = (colspan, rowspan)
            cells.append(convert_cell(cell))
        rows.append(TableRow(cells, spans, group))
    return rows


_NON_VISIBLE_TAGS: frozenset[str] = frozenset({"template", "iframe", "object", "embed", "noscript"})
_IMPORTANT_SUFFIX_RE = re.compile(r"\s*!important\s*$", re.IGNORECASE)


def _has_hidden_inline_style(style: str) -> bool:
    """Return True when an inline ``style`` attribute explicitly hides the element."""
    for declaration in style.split(";"):
        colon = declaration.find(":")
        if colon == -1:
            continue
        prop = declaration[:colon].strip().lower()
        if prop not in ("display", "visibility"):
            continue
        value = _IMPORTANT_SUFFIX_RE.sub("", declaration[colon + 1 :].strip().lower())
        if (prop == "display" and value == "none") or (prop == "visibility" and value in ("hidden", "collapse")):
            return True
    return False


def is_hidden_dom_element(node: Tag) -> bool:
    """Return True when *node* is non-visible markup whose text should never enter LLM context.

    Targets non-rendered containers (``template``, ``iframe``, ``object``, ``embed``, ``noscript``),
    HTML ``hidden`` (excluding ``hidden="until-found"``), ``aria-hidden="true"``, ``<input type="hidden">``,
    and inline ``display:none`` / ``visibility:hidden|collapse`` styles to neutralize hidden DOM prompt injection.
    """
    if node.name in _NON_VISIBLE_TAGS:
        return True
    attrs = node.attrs
    if not attrs:
        return False
    if "hidden" in attrs:
        hidden_val = attrs.get("hidden")
        if not isinstance(hidden_val, str) or hidden_val.strip().lower() != "until-found":
            return True
    aria_hidden = attrs.get("aria-hidden")
    if isinstance(aria_hidden, str) and aria_hidden.strip().lower() == "true":
        return True
    if node.name == "input":
        input_type = attrs.get("type")
        if isinstance(input_type, str) and input_type.strip().lower() == "hidden":
            return True
    style = attrs.get("style")
    return isinstance(style, str) and bool(style) and _has_hidden_inline_style(style)


def strip_non_visible_elements(root: Tag) -> None:
    """Iteratively remove non-visible elements and their subtrees under *root*."""
    stack: list[Tag] = [root]
    while stack:
        node = stack.pop()
        if node is not root and is_hidden_dom_element(node):
            node.decompose()
            continue
        for child in node.children:
            if isinstance(child, Tag):
                stack.append(child)
