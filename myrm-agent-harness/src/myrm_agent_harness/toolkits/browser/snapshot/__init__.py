"""Snapshot module - the browser's own ARIA text turned into the snapshot the model reads.


[OUTPUT]
- PageCapture, capture_page_snapshot: the one page-level capture (agent snapshot, navigation preview, inspector, takeover trace)
- restore_page_refs: lets the browser resolve the refs of the whole page again after a capture of part of it
- BBox, RefInfo, RefReach, SnapshotMeta, ViewportMetrics, AriaNode, EnhancedNode: pipeline data types
- parse_ref: the frame number and element number a browser ref spells
- calculate_semantic_position: coarse 3x3-grid description of where a box is
- parse_aria_text, enhance_aria_tree, render_aria_text: the parser, enhancer and renderer layers

[POS]
Snapshot module. One `aria_snapshot(mode="ai")` call is the source of both the tree and every ref; the layers only
interpret it:
1. aria_acquisition: page-level capture (native text, password masking, blocking marks) - the single entry point
2. aria_parser: line parser of the native text (total, never infers a type)
3. aria_roles: which roles are interactive / content, which nodes a scope admits
4. aria_enhancer: addressable refs, `[blocked]` marks, hover hints, page-absolute boxes
5. aria_renderer + aria_budget: native-style text, `compact`, the lines a token budget keeps
6. element_detectors + detector_scripts: page-side detectors (blocking layer, hover surfaces)
7. aria_types: immutable data types

Core capabilities: browser-native element identity + multi-frame and open-shadow-DOM coverage in one call + semantic
position enhancement + immutable data structures
"""

from .aria_acquisition import PageCapture, capture_page_snapshot, restore_page_refs
from .aria_enhancer import enhance_aria_tree
from .aria_parser import parse_aria_text
from .aria_renderer import render_aria_text
from .aria_types import (
    AriaNode,
    BBox,
    EnhancedNode,
    RefInfo,
    RefReach,
    SnapshotMeta,
    ViewportMetrics,
    calculate_semantic_position,
    parse_ref,
)

__all__ = [
    "AriaNode",
    "BBox",
    "EnhancedNode",
    "PageCapture",
    "RefInfo",
    "RefReach",
    "SnapshotMeta",
    "ViewportMetrics",
    "calculate_semantic_position",
    "capture_page_snapshot",
    "enhance_aria_tree",
    "parse_aria_text",
    "parse_ref",
    "render_aria_text",
    "restore_page_refs",
]
