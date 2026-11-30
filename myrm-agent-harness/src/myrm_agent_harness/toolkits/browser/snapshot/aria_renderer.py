"""ARIA tree renderer (Layer 4).

[INPUT]
- toolkits.browser.snapshot.aria_budget::BudgetLine, fit_to_budget (POS: which printed lines a token budget keeps)
- toolkits.browser.snapshot.aria_roles::CURSOR_POINTER_ATTR (POS: the pointer-cursor attribute the browser reports)
- toolkits.browser.snapshot.aria_types::EnhancedNode (POS: pipeline data types)

[OUTPUT]
- render_aria_text: EnhancedNode tree -> the text the model reads, and whether the token budget cut it

[POS]
Layer 4 of the ARIA snapshot pipeline. The text is the browser's own notation (`- button "Delete" [ref=e16]`): a
line always carries role, name and states; a ref appears only on addressable nodes; an element an open layer covers
is prefixed `[blocked]` and has no ref. `compact` leaves out the lines that say nothing (no name, no text, no ref)
and keeps the nesting of the rest. `max_tokens` keeps the lines the model needs most (the page's own content and
every ref before navigation and footers) and ends the text with a line that says how many it left out.
"""

from __future__ import annotations

import json

from .aria_budget import (
    CHARS_PER_TOKEN,
    DEFAULT_SECTION_WEIGHT,
    BudgetLine,
    fit_to_budget,
    line_weight,
    section_weight,
)
from .aria_roles import CURSOR_POINTER_ATTR
from .aria_types import EnhancedNode

_OMITTED_NOTICE = (
    "(... {count} more lines omitted to fit max_tokens={max_tokens}; use selector to read a region in full)"
)


def _is_filler(enhanced: EnhancedNode) -> bool:
    """A line that carries nothing the model can read or act on."""
    node = enhanced.node
    return not (
        enhanced.ref_id
        or enhanced.is_blocked
        or enhanced.hover_hint
        or node.name
        or node.text_raw is not None
        or node.props
        or node.role == "text"
    )


def _format_line(enhanced: EnhancedNode, depth: int) -> str:
    node = enhanced.node
    parts = ["  " * depth, "- "]
    if enhanced.is_blocked:
        parts.append("[blocked] ")
    parts.append(node.role)
    if node.name:
        parts.append(f" {json.dumps(node.name, ensure_ascii=False)}")
    parts.extend(f" [{attr}]" for attr in node.attrs if attr != CURSOR_POINTER_ATTR)
    if enhanced.ref_id:
        parts.append(f" [ref={enhanced.ref_id}]")
    if CURSOR_POINTER_ATTR in node.attrs:
        parts.append(f" [{CURSOR_POINTER_ATTR}]")
    if enhanced.position:
        parts.append(f" {enhanced.position}")
    if enhanced.hover_hint:
        parts.append(f" {enhanced.hover_hint}")
    if node.text_raw is not None:
        parts.append(f": {node.text_raw}")
    elif enhanced.children or node.props:
        parts.append(":")
    return "".join(parts)


def _collect(nodes: list[EnhancedNode], compact: bool) -> list[BudgetLine]:
    """The lines the tree prints in page order, each knowing which printed line it sits under."""
    lines: list[BudgetLine] = []

    def visit(enhanced: EnhancedNode, depth: int, parent: int, section: float) -> None:
        section = section_weight(enhanced.node.role, section)
        child_depth, child_parent = depth, parent
        if not (compact and _is_filler(enhanced)):
            rows = [_format_line(enhanced, depth)]
            rows.extend(f"{'  ' * (depth + 1)}- /{key}: {value}" for key, value in enhanced.node.props)
            lines.append(BudgetLine("\n".join(rows), parent, line_weight(section, bool(enhanced.ref_id))))
            child_depth, child_parent = depth + 1, len(lines) - 1
        for child in enhanced.children:
            visit(child, child_depth, child_parent, section)

    for node in nodes:
        visit(node, 0, -1, DEFAULT_SECTION_WEIGHT)
    return lines


def render_aria_text(nodes: list[EnhancedNode], *, compact: bool = False, max_tokens: int = 0) -> tuple[str, bool]:
    """Render the enhanced tree as text.

    Args:
        nodes: EnhancedNode tree from the enhancer.
        compact: Leave out lines with no name, text or ref; the rest keeps its nesting.
        max_tokens: Token budget (0 = unlimited); text over budget keeps the lines the model needs most, in page
            order, and ends with a line that counts the ones left out.

    Returns:
        (text, truncated): the text and whether the budget cut it.
    """
    lines = _collect(nodes, compact)
    if max_tokens > 0:
        kept = fit_to_budget(lines, max_tokens * CHARS_PER_TOKEN)
        if not all(kept):
            shown = [line.text for line, keep in zip(lines, kept, strict=True) if keep]
            omitted = sum(line.text.count("\n") + 1 for line, keep in zip(lines, kept, strict=True) if not keep)
            shown.append(_OMITTED_NOTICE.format(count=omitted, max_tokens=max_tokens))
            return "\n".join(shown), True
    return "\n".join(line.text for line in lines), False
