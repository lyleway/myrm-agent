"""The enhancer only filters: refs are the browser's own, and a node is addressable by scope and by open layers."""

from __future__ import annotations

from myrm_agent_harness.toolkits.browser.snapshot.aria_enhancer import enhance_aria_tree
from myrm_agent_harness.toolkits.browser.snapshot.aria_parser import iter_nodes, parse_aria_text
from myrm_agent_harness.toolkits.browser.snapshot.aria_types import EnhancedNode, ViewportMetrics
from myrm_agent_harness.toolkits.browser.tools._semantic_risk import SemanticRiskLevel, classify_interaction_risk

_PAGE = """\
- document [ref=e1]:
  - heading "Shop" [level=1] [ref=e2]
  - button "Buy" [ref=e3]
  - generic [ref=e4] [cursor=pointer]
  - generic [ref=e5]
  - option "Red"
"""


def _flatten(nodes: list[EnhancedNode]) -> dict[str, EnhancedNode]:
    found: dict[str, EnhancedNode] = {}
    stack = list(nodes)
    while stack:
        node = stack.pop()
        found[node.node.ref or f"<{node.node.role} {node.node.name}>"] = node
        stack.extend(node.children)
    return found


class TestScope:
    def test_interactive_scope_addresses_controls_and_pointer_cursor_elements(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="interactive")

        assert {ref: info.role for ref, info in refs.items()} == {"e3": "button", "e4": "generic"}

    def test_content_scope_adds_content_nodes(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="content")

        assert set(refs) == {"e2", "e3", "e4"}

    def test_content_only_scope_leaves_controls_out(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="content-only")

        assert set(refs) == {"e2"}

    def test_full_scope_addresses_every_node_that_has_a_ref(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="full")

        assert set(refs) == {"e1", "e2", "e3", "e4", "e5"}

    def test_a_node_without_a_ref_is_never_addressable(self) -> None:
        enhanced, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="full")

        option = _flatten(enhanced)["<option Red>"]
        assert option.ref_id is None
        assert all(info.name != "Red" for info in refs.values())

    def test_the_ref_is_the_browsers_not_a_counter(self) -> None:
        enhanced, _ = enhance_aria_tree(parse_aria_text("- button [ref=f7e42]"), scope="interactive")

        assert enhanced[0].ref_id == "f7e42"

    def test_the_table_records_role_and_name_for_the_approval_gate(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="interactive")

        assert (refs["e3"].role, refs["e3"].name) == ("button", "Buy")


class TestLabels:
    _DIV = "- generic [ref=e1] [cursor=pointer]: Delete account"

    def test_a_clickable_element_without_a_name_is_labelled_by_its_text(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(self._DIV), scope="interactive")

        assert (refs["e1"].role, refs["e1"].name) == ("generic", "Delete account")

    def test_the_approval_gate_reads_the_text_of_a_clickable_div(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text(self._DIV), scope="interactive")

        assert classify_interaction_risk("click", refs["e1"]).level is SemanticRiskLevel.HIGH


class TestBlockedElements:
    def test_a_blocked_element_is_marked_and_not_addressable(self) -> None:
        enhanced, refs = enhance_aria_tree(parse_aria_text(_PAGE), scope="interactive", blocked={"e3"})

        buy = _flatten(enhanced)["e3"]
        assert (buy.is_blocked, buy.ref_id) == (True, None)
        assert "e3" not in refs
        assert "e4" in refs

    def test_blocking_leaves_the_rest_of_the_tree_intact(self) -> None:
        enhanced, _ = enhance_aria_tree(parse_aria_text(_PAGE), scope="interactive", blocked={"e3"})

        assert [child.node.ref for child in enhanced[0].children] == ["e2", "e3", "e4", "e5", None]


class TestHover:
    def test_a_trigger_carries_the_items_its_hover_reveals(self) -> None:
        enhanced, _ = enhance_aria_tree(
            parse_aria_text('- button "Menu" [ref=e1]'),
            hover_surfaces=[{"triggerName": "Menu", "subItems": ["A", "B"]}],
        )

        assert enhanced[0].hover_hint == "[hover first: A | B]"

    def test_the_hint_lists_at_most_five_items(self) -> None:
        enhanced, _ = enhance_aria_tree(
            parse_aria_text('- button "Menu" [ref=e1]'),
            hover_surfaces=[{"triggerName": "Menu", "subItems": list("ABCDEFG")}],
        )

        assert enhanced[0].hover_hint == "[hover first: A | B | C | D | E]"

    def test_a_surface_without_items_gives_no_hint(self) -> None:
        enhanced, _ = enhance_aria_tree(
            parse_aria_text('- button "Menu" [ref=e1]'), hover_surfaces=[{"triggerName": "Menu", "subItems": []}]
        )

        assert enhanced[0].hover_hint is None


class TestBoxes:
    _VIEWPORT = ViewportMetrics(scroll_x=10, scroll_y=100, width=1280, height=720)

    def test_a_native_box_becomes_page_absolute_with_the_viewport_origin_kept(self) -> None:
        _, refs = enhance_aria_tree(
            parse_aria_text('- button "Go" [ref=e1] [box=20,30,100,40]'), viewport=self._VIEWPORT
        )

        bbox = refs["e1"].bbox
        assert bbox is not None
        assert (bbox.x, bbox.y, bbox.width, bbox.height) == (30, 130, 100, 40)
        assert (bbox.centerX, bbox.centerY) == (80, 150)
        assert (bbox.viewport_x, bbox.viewport_y) == (20, 30)
        assert (bbox.viewport_width, bbox.viewport_height) == (1280, 720)
        assert refs["e1"].position == "at top-left"

    def test_an_iframe_box_is_the_origin_of_everything_inside_it(self) -> None:
        text = """\
- iframe [ref=e1] [box=100,200,500,300]:
  - button "In frame" [ref=f1e1] [box=10,20,50,20]
"""
        _, refs = enhance_aria_tree(parse_aria_text(text), scope="full", viewport=self._VIEWPORT)

        inner = refs["f1e1"].bbox
        assert inner is not None
        assert (inner.viewport_x, inner.viewport_y) == (110, 220)
        assert (inner.x, inner.y) == (120, 320)

    def test_nested_iframes_add_their_origins(self) -> None:
        text = """\
- iframe [ref=e1] [box=100,100,800,600]:
  - iframe [ref=f1e1] [box=10,10,400,300]:
    - button "Deep" [ref=f2e1] [box=5,5,20,20]
"""
        _, refs = enhance_aria_tree(parse_aria_text(text), scope="full", viewport=ViewportMetrics(0, 0, 1280, 720))

        deep = refs["f2e1"].bbox
        assert deep is not None
        assert (deep.viewport_x, deep.viewport_y) == (115, 115)

    def test_an_empty_box_is_no_box(self) -> None:
        _, refs = enhance_aria_tree(
            parse_aria_text('- button "Hidden" [ref=e1] [box=0,0,0,0]'), viewport=self._VIEWPORT
        )

        assert refs["e1"].bbox is None
        assert refs["e1"].position is None

    def test_without_a_viewport_nothing_is_measured(self) -> None:
        _, refs = enhance_aria_tree(parse_aria_text('- button "Go" [ref=e1] [box=20,30,100,40]'))

        assert refs["e1"].bbox is None

    def test_every_parsed_node_is_enhanced_once(self) -> None:
        nodes = parse_aria_text(_PAGE)
        enhanced, _ = enhance_aria_tree(nodes, scope="full")

        assert len(_flatten(enhanced)) == len(list(iter_nodes(nodes)))
