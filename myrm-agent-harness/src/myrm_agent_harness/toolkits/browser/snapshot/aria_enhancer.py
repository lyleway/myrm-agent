"""ARIA tree enhancer (Layer 3).

Decides which nodes of the browser's tree the model may address, marks the ones an open layer covers, and measures where
addressable elements are. Pure function: it reads the parsed tree and returns new objects.

[INPUT]
- toolkits.browser.snapshot.aria_parser::node_label (POS: what recognises an element: its name, else its text)
- toolkits.browser.snapshot.aria_roles::in_scope (POS: which nodes a snapshot scope hands refs to)
- toolkits.browser.snapshot.aria_types::AriaNode, BBox, EnhancedNode, RefInfo, ViewportMetrics, calculate_semantic_position (POS: pipeline data types)

[OUTPUT]
- enhance_aria_tree: AriaNode tree -> (EnhancedNode tree, refs of the addressable nodes)

[POS]
Layer 3 of the ARIA snapshot pipeline. Every node of the browser's text already carries the browser's element
reference; the enhancer only filters. A node is addressable when its scope admits it and no open layer covers it, and
then its ref is the browser's own. Boxes arrive viewport-relative (frame-relative inside an iframe) and leave
page-absolute: the iframe element's own box is the origin of everything below it.
"""

from __future__ import annotations

from collections.abc import Collection

from .aria_parser import node_label
from .aria_roles import in_scope
from .aria_types import AriaNode, BBox, EnhancedNode, RefInfo, ViewportMetrics, calculate_semantic_position

_MAX_HOVER_ITEMS = 5


def _hover_hints(hover_surfaces: list[dict[str, object]] | None) -> dict[str, str]:
    """Hover hint per trigger name."""
    hints: dict[str, str] = {}
    for surface in hover_surfaces or ():
        trigger = str(surface.get("triggerName", "")).strip()
        items = surface.get("subItems", [])
        if trigger and isinstance(items, list) and items:
            hints[trigger] = f"[hover first: {' | '.join(str(item) for item in items[:_MAX_HOVER_ITEMS])}]"
    return hints


def _bbox_of(box: tuple[int, int, int, int], origin: tuple[int, int], viewport: ViewportMetrics) -> BBox | None:
    """Page-absolute box of a native box measured from ``origin`` (the viewport-relative origin of its frame)."""
    x, y, width, height = box
    if width <= 0 or height <= 0:
        return None
    viewport_x, viewport_y = x + origin[0], y + origin[1]
    page_x, page_y = viewport_x + viewport.scroll_x, viewport_y + viewport.scroll_y
    return BBox(
        x=page_x,
        y=page_y,
        width=width,
        height=height,
        centerX=page_x + width // 2,
        centerY=page_y + height // 2,
        viewport_x=viewport_x,
        viewport_y=viewport_y,
        viewport_width=viewport.width,
        viewport_height=viewport.height,
    )


def enhance_aria_tree(
    nodes: list[AriaNode],
    *,
    scope: str = "interactive",
    blocked: Collection[str] = frozenset(),
    hover_surfaces: list[dict[str, object]] | None = None,
    viewport: ViewportMetrics | None = None,
) -> tuple[list[EnhancedNode], dict[str, RefInfo]]:
    """Enhance the parsed tree for one snapshot request.

    Args:
        nodes: AriaNode tree from the parser.
        scope: Which nodes are addressable: ``interactive`` (buttons, links, inputs), ``content-only`` (headings,
            cells, images), ``content`` (both) or ``full`` (every node).
        blocked: Refs of the interactive elements an open layer covers; they are marked and not addressable.
        hover_surfaces: Triggers whose sub-menus appear on hover, by trigger name.
        viewport: Scroll offset and size; when given, addressable nodes that carry a native box get a bbox and a
            semantic position.

    Returns:
        (enhanced_tree, refs): refs maps each addressable ref to its role and label (name, else the text it shows).
    """
    hover_hints = _hover_hints(hover_surfaces)
    refs: dict[str, RefInfo] = {}

    def enhance(node: AriaNode, origin: tuple[int, int]) -> EnhancedNode:
        is_blocked = node.ref is not None and node.ref in blocked
        ref_id = (
            node.ref if node.ref is not None and not is_blocked and in_scope(node.role, node.attrs, scope) else None
        )
        bbox = _bbox_of(node.box, origin, viewport) if ref_id and node.box and viewport else None
        position = calculate_semantic_position(bbox) if bbox else None
        if ref_id:
            refs[ref_id] = RefInfo(role=node.role, name=node_label(node), bbox=bbox, position=position)

        child_origin = origin
        if node.role == "iframe" and node.box:
            child_origin = (origin[0] + node.box[0], origin[1] + node.box[1])
        return EnhancedNode(
            node=node,
            ref_id=ref_id,
            bbox=bbox,
            position=position,
            children=tuple(enhance(child, child_origin) for child in node.children),
            hover_hint=hover_hints.get(node.name) if node.name else None,
            is_blocked=is_blocked,
        )

    return [enhance(node, (0, 0)) for node in nodes], refs
