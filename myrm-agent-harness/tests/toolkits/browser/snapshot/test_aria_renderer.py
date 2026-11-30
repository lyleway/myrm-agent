"""The rendered snapshot is the browser's own notation, with a ref only where an element is addressable."""

from __future__ import annotations

from collections.abc import Collection

from myrm_agent_harness.toolkits.browser.snapshot.aria_enhancer import enhance_aria_tree
from myrm_agent_harness.toolkits.browser.snapshot.aria_parser import parse_aria_text
from myrm_agent_harness.toolkits.browser.snapshot.aria_renderer import render_aria_text
from myrm_agent_harness.toolkits.browser.snapshot.aria_types import ViewportMetrics

_PAGE = """\
- document [ref=e1]:
  - heading "Shop" [level=1] [ref=e2]
  - link "Cart" [ref=e3] [cursor=pointer]:
    - /url: /cart
  - textbox "Search" [ref=e4]: query
  - paragraph [ref=e5]: Hello"""


def _render(
    text: str,
    *,
    scope: str = "full",
    compact: bool = False,
    max_tokens: int = 0,
    blocked: Collection[str] = (),
    hover_surfaces: list[dict[str, object]] | None = None,
    viewport: ViewportMetrics | None = None,
) -> tuple[str, bool]:
    enhanced, _ = enhance_aria_tree(
        parse_aria_text(text), scope=scope, blocked=blocked, hover_surfaces=hover_surfaces, viewport=viewport
    )
    return render_aria_text(enhanced, compact=compact, max_tokens=max_tokens)


class TestNotation:
    def test_every_addressable_node_is_written_as_the_browser_wrote_it(self) -> None:
        assert _render(_PAGE) == (_PAGE, False)

    def test_a_node_outside_the_scope_keeps_its_line_but_loses_the_ref(self) -> None:
        tree, _ = _render(_PAGE, scope="interactive")

        assert '- heading "Shop" [level=1]\n' in tree
        assert '- link "Cart" [ref=e3] [cursor=pointer]:' in tree

    def test_names_are_json_quoted_and_keep_their_characters(self) -> None:
        tree, _ = _render(r'- button "He said \"hi\" \u00e9 提交" [ref=e1]')

        assert tree == '- button "He said \\"hi\\" é 提交" [ref=e1]'

    def test_a_node_that_only_has_a_url_still_ends_with_a_colon(self) -> None:
        tree, _ = _render("- link [ref=e1]:\n  - /url: /x")

        assert tree == "- link [ref=e1]:\n  - /url: /x"

    def test_position_and_hover_hint_follow_the_ref(self) -> None:
        tree, _ = _render(
            '- button "Menu" [ref=e1] [box=0,0,100,40]',
            hover_surfaces=[{"triggerName": "Menu", "subItems": ["A", "B"]}],
            viewport=ViewportMetrics(0, 0, 1280, 720),
        )

        assert tree == '- button "Menu" [ref=e1] at top-left [hover first: A | B]'

    def test_the_native_box_is_not_printed(self) -> None:
        tree, _ = _render('- button "Go" [ref=e1] [box=0,0,100,40]')

        assert "box=" not in tree


class TestBlockedElements:
    def test_a_blocked_element_is_prefixed_and_has_no_ref(self) -> None:
        tree, _ = _render('- button "Buy" [ref=e1]\n- button "Close" [ref=e2]', scope="interactive", blocked={"e1"})

        assert tree == '- [blocked] button "Buy"\n- button "Close" [ref=e2]'


class TestCompact:
    def test_lines_that_say_nothing_are_left_out_and_the_nesting_of_the_rest_is_kept(self) -> None:
        text = """\
- document [ref=e1]:
  - generic [ref=e2]:
    - generic [ref=e3]:
      - button "Go" [ref=e4]
    - list [ref=e5]:
      - listitem [ref=e6]:
        - link "Home" [ref=e7]"""

        tree, _ = _render(text, scope="interactive", compact=True)

        assert tree == '- button "Go" [ref=e4]\n- link "Home" [ref=e7]'

    def test_a_line_with_a_name_or_text_is_kept_even_without_a_ref(self) -> None:
        text = '- list [ref=e1]:\n  - heading "Title" [ref=e2]\n  - paragraph [ref=e3]: body\n  - generic [ref=e4]'

        tree, _ = _render(text, scope="interactive", compact=True)

        assert tree == '- heading "Title"\n- paragraph: body'

    def test_the_default_keeps_every_line(self) -> None:
        tree, _ = _render("- document [ref=e1]:\n  - generic [ref=e2]", scope="interactive")

        assert tree == "- document:\n  - generic"


class TestBudget:
    _LIST = "- main [ref=e1]:\n" + "\n".join(f'  - button "Button number {i}" [ref=e{i + 2}]' for i in range(200))

    def test_a_tree_within_the_budget_is_written_whole(self) -> None:
        assert _render(self._LIST, max_tokens=100_000) == _render(self._LIST)

    def test_a_tree_over_the_budget_is_cut_to_the_budget_and_counts_what_it_left_out(self) -> None:
        full, _ = _render(self._LIST)

        tree, truncated = _render(self._LIST, max_tokens=100)

        body, notice = tree.rsplit("\n", 1)
        left_out = len(full.splitlines()) - len(body.splitlines())
        assert truncated is True
        assert len(body) <= 100 * 4
        assert (
            notice
            == f"(... {left_out} more lines omitted to fit max_tokens=100; use selector to read a region in full)"
        )

    def test_what_is_kept_keeps_the_page_order_and_the_nesting(self) -> None:
        tree, _ = _render(self._LIST, max_tokens=100)

        lines = tree.splitlines()[:-1]
        assert lines[0] == "- main [ref=e1]:"
        assert lines[1:] == [f'  - button "Button number {i}" [ref=e{i + 2}]' for i in range(len(lines) - 1)]

    def test_the_page_is_kept_before_the_navigation_around_it(self) -> None:
        menu = "\n".join(f'  - link "Menu {i}" [ref=e{i + 10}]' for i in range(60))
        page = f'- navigation:\n{menu}\n- main:\n  - button "Buy now" [ref=e1]\n  - link "Terms" [ref=e2]'

        tree, truncated = _render(page, max_tokens=60)

        assert truncated is True
        assert '- button "Buy now" [ref=e1]' in tree
        assert '- link "Terms" [ref=e2]' in tree
        assert tree.count("Menu") < 60

    def test_a_ref_is_kept_before_text_that_is_not_in_a_landmark(self) -> None:
        page = "\n".join(f"- paragraph: filler text number {i}" for i in range(40)) + '\n- button "Pay" [ref=e1]'

        # 140 characters: four paragraphs would fill them and leave no room for the button that comes after
        tree, _ = _render(page, max_tokens=35)

        assert '- button "Pay" [ref=e1]' in tree

    def test_a_line_that_compact_leaves_out_does_not_use_up_the_budget(self) -> None:
        wrappers = "".join(f"{'  ' * i}- generic:\n" for i in range(40))
        page = f'{wrappers}{"  " * 40}- button "Go" [ref=e1]'

        assert _render(page, compact=True, max_tokens=10) == ('- button "Go" [ref=e1]', False)

    def test_a_property_line_is_counted_with_its_node(self) -> None:
        page = "\n".join(f'- link "Item {i}" [ref=e{i + 1}]:\n  - /url: /item/{i}' for i in range(40))

        tree, _ = _render(page, max_tokens=40)

        body, notice = tree.rsplit("\n", 1)
        lines = body.splitlines()
        assert len(body) <= 40 * 4
        assert len(lines) % 2 == 0
        assert all(line.startswith("  - /url:") for line in lines[1::2])
        assert notice.startswith(f"(... {80 - len(lines)} more lines omitted")
