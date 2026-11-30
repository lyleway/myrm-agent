"""Types of the ARIA snapshot pipeline.

The pipeline turns the browser's own ARIA text into the snapshot the model reads:
native text (acquisition) -> AriaNode tree (parser) -> EnhancedNode tree + refs (enhancer) -> text (renderer).

[INPUT]
(none)

[OUTPUT]
- BBox: element bounding box in page-absolute and viewport-relative coordinates
- RefInfo: what the snapshot knows about one ref (role, label, optional bbox and position)
- RefReach: the refs the browser still resolves after a capture of part of the page, and the number of the top frame
- SnapshotMeta: snapshot metadata (ref count + token estimate)
- ViewportMetrics: scroll offset and size of the viewport the boxes were measured in
- AriaNode: one line of the native ARIA text, with its children (parser output)
- EnhancedNode: node with its addressable ref, position and states (enhancer output)
- parse_ref: the frame number and element number a browser ref spells
- calculate_semantic_position: coarse 3x3-grid description of where a box is

[POS]
Core data types of the ARIA snapshot pipeline. A ref is the browser's own element reference (`e16`, `f2e5`): the
types carry it unchanged and never derive one; `parse_ref` only reads what the browser wrote.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import NamedTuple


class BBox(NamedTuple):
    """Element bounding box: page-absolute x/y/center plus the viewport-relative origin and the viewport size."""

    x: int
    y: int
    width: int
    height: int
    centerX: int  # noqa: N815  match JS getBoundingClientRect API
    centerY: int  # noqa: N815  match JS getBoundingClientRect API
    viewport_x: int
    viewport_y: int
    viewport_width: int
    viewport_height: int


class RefInfo(NamedTuple):
    """What a snapshot recorded about an addressable ref: its role and name (the approval gate classifies by them)
    and, when boxes were requested, where the element is. ``name`` is the element's label: its accessible name, else
    the text it shows (a clickable ``div`` has no accessible name)."""

    role: str
    name: str
    bbox: BBox | None = None
    position: str | None = None


class RefReach(NamedTuple):
    """What the browser resolves by ref after a capture that covered only part of the page: the refs in ``refs``.
    ``top_frame`` is the frame number of the tab's top document, the one frame whose refs a whole-page capture brings
    back without risk (see ``parse_ref``)."""

    refs: frozenset[str]
    top_frame: int | None


class SnapshotMeta(NamedTuple):
    """Quantitative metadata about a snapshot, enabling informed optimization decisions."""

    ref_count: int
    estimated_tokens: int


class ViewportMetrics(NamedTuple):
    """Scroll offset and size of the page's viewport; native boxes are viewport-relative, bboxes page-absolute."""

    scroll_x: int
    scroll_y: int
    width: int
    height: int


@dataclass(slots=True)
class AriaNode:
    """One line of the browser's ARIA text.

    ``text_raw`` and ``props`` keep the line's own spelling (inline text as written, ``/url`` child lines), so a
    node renders back exactly as the browser wrote it. ``role`` is ``text`` for the browser's ``- text: …`` lines.
    """

    role: str
    name: str = ""
    ref: str | None = None
    attrs: tuple[str, ...] = ()
    box: tuple[int, int, int, int] | None = None
    text_raw: str | None = None
    props: list[tuple[str, str]] = field(default_factory=list)
    children: list[AriaNode] = field(default_factory=list)
    indent: int = 0


@dataclass(frozen=True, slots=True)
class EnhancedNode:
    """An ARIA node as the model sees it (enhancer output).

    ``ref_id`` is set only when the element is addressable in the requested scope and not blocked by an open layer;
    ``is_blocked`` marks an element an open layer covers. Immutable, so the truncator can share subtrees.
    """

    node: AriaNode
    ref_id: str | None = None
    bbox: BBox | None = None
    position: str | None = None
    children: tuple[EnhancedNode, ...] = ()
    hover_hint: str | None = None
    is_blocked: bool = False

    def __repr__(self) -> str:
        return f"EnhancedNode(role={self.node.role!r}, ref_id={self.ref_id!r}, children={len(self.children)})"


_REF_RE = re.compile(r"^(?:f(\d+))?e(\d+)$")


def parse_ref(ref: str) -> tuple[int, int] | None:
    """Frame number and element number of a browser ref: ``e5`` is (0, 5), ``f2e5`` is (2, 5); None for another shape.

    The browser numbers frames in the order it creates them and numbers the tab's top frame anew with every document
    after the first, so the refs of a tab's top document carry a frame prefix from its second page on, while an
    iframe keeps its number when it navigates in place.
    """
    matched = _REF_RE.match(ref)
    return None if matched is None else (int(matched[1] or 0), int(matched[2]))


def calculate_semantic_position(bbox: BBox) -> str:
    """Calculate a semantic position descriptor from a bounding box (companion utility).

    Maps absolute coordinates to human-readable position like "at top-left".
    Uses 3x3 grid division: top/center/bottom x left/center/right.

    Args:
        bbox: BBox instance with centerX/centerY and viewport dimensions.

    Returns:
        Position string like "at top-left", "at center", "at right".
    """
    vw = bbox.viewport_width
    vh = bbox.viewport_height

    vertical = "top" if bbox.centerY < vh * 0.33 else "bottom" if bbox.centerY > vh * 0.67 else "center"
    horizontal = "left" if bbox.centerX < vw * 0.33 else "right" if bbox.centerX > vw * 0.67 else "center"

    if vertical == "center" and horizontal == "center":
        return "at center"
    if vertical == "center":
        return f"at {horizontal}"
    if horizontal == "center":
        return f"at {vertical}"
    return f"at {vertical}-{horizontal}"
