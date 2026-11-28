"""ARIA tree renderer (Layer 4).

[INPUT]
- toolkits.browser.snapshot.aria_roles::CURSOR_POINTER_ATTR (POS: the pointer-cursor attribute the browser reports)
- toolkits.browser.snapshot.aria_types::EnhancedNode (POS: pipeline data types)
- utils.tree_truncator::truncate_aria_tree (POS: Budget-aware truncation of ARIA accessibility trees by token budget and semantic weight, keeping every retained node structurally intact.)

[OUTPUT]
- render_aria_text: EnhancedNode tree -> the text the model reads, and whether the token budget cut it

[POS]
Layer 4 of the ARIA snapshot pipeline. The text is the browser's own notation (`- button "Delete" [ref=e16]`): a
line always carries role, name and states; a ref appears only on addressable nodes; an element an open layer covers
is prefixed `[blocked]` and has no ref. `compact` leaves out the lines that say nothing (no name, no text, no ref)
and keeps the nesting of the rest. `max_tokens` keeps the highest-weight subtrees within the budget.
"""

from __future__ import annotations

import json

from .aria_roles import CURSOR_POINTER_ATTR
from .aria_types import EnhancedNode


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


def render_aria_text(nodes: list[EnhancedNode], *, compact: bool = False, max_tokens: int = 0) -> tuple[str, bool]:
    """Render the enhanced tree as text.

    Args:
        nodes: EnhancedNode tree from the enhancer.
        compact: Leave out lines with no name, text or ref; the rest keeps its nesting.
        max_tokens: Token budget (0 = unlimited); a tree over budget keeps its highest-weight subtrees.

    Returns:
        (text, truncated): the text and whether the budget cut it.
    """
    truncated = False
    if max_tokens > 0:
        from myrm_agent_harness.utils.tree_truncator import truncate_aria_tree

        nodes, truncated = truncate_aria_tree(nodes, max_tokens)

    lines: list[str] = []

    def render(enhanced: EnhancedNode, depth: int) -> None:
        child_depth = depth
        if not (compact and _is_filler(enhanced)):
            lines.append(_format_line(enhanced, depth))
            lines.extend(f"{'  ' * (depth + 1)}- /{key}: {value}" for key, value in enhanced.node.props)
            child_depth = depth + 1
        for child in enhanced.children:
            render(child, child_depth)

    for node in nodes:
        render(node, 0)
    return "\n".join(lines), truncated
