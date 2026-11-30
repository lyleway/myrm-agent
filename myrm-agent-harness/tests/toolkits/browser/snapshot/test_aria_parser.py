"""The line parser reads the browser's ARIA text as written: it never converts a value and never drops a line."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.browser.snapshot.aria_parser import (
    decode_scalar,
    iter_nodes,
    node_label,
    parse_aria_text,
)

_PAGE = """\
- document [ref=e1]:
  - heading "Shop" [level=1] [ref=e2]
  - list [ref=e3]:
    - listitem [ref=e4]:
      - link "Cart" [ref=e5] [cursor=pointer]:
        - /url: /cart
  - textbox "Search" [ref=e6]: query"""


class TestStructure:
    def test_nesting_follows_the_indent(self) -> None:
        (document,) = parse_aria_text(_PAGE)

        assert [child.role for child in document.children] == ["heading", "list", "textbox"]
        link = document.children[1].children[0].children[0]
        assert (link.role, link.name, link.indent) == ("link", "Cart", 3)

    def test_every_node_keeps_the_ref_the_browser_gave_it(self) -> None:
        refs = [node.ref for node in iter_nodes(parse_aria_text(_PAGE))]

        assert refs == ["e1", "e2", "e3", "e4", "e5", "e6"]

    def test_state_tokens_stay_in_the_order_written_and_the_ref_leaves_them(self) -> None:
        heading = parse_aria_text('- heading "Shop" [level=1] [ref=e2]')[0]
        link = parse_aria_text('- link "Cart" [ref=e5] [cursor=pointer]')[0]

        assert heading.attrs == ("level=1",)
        assert link.attrs == ("cursor=pointer",)

    def test_url_lines_are_properties_of_the_node_above(self) -> None:
        link = parse_aria_text(_PAGE)[0].children[1].children[0].children[0]

        assert link.props == [("url", "/cart")]
        assert link.children == []

    def test_inline_text_is_kept_as_written(self) -> None:
        textbox = parse_aria_text(_PAGE)[0].children[2]

        assert textbox.text_raw == "query"
        assert textbox.children == []

    def test_a_parent_without_inline_text_has_none(self) -> None:
        assert parse_aria_text("- list [ref=e1]:\n  - listitem [ref=e2]")[0].text_raw is None

    def test_text_lines_are_text_nodes(self) -> None:
        (node,) = parse_aria_text("- text: hello there")

        assert (node.role, node.text_raw) == ("text", "hello there")

    def test_a_line_indented_too_deep_still_attaches_to_the_deepest_node(self) -> None:
        (root,) = parse_aria_text("- list [ref=e1]:\n      - listitem [ref=e2]")

        assert [child.ref for child in root.children] == ["e2"]

    def test_lines_that_are_not_list_items_are_skipped(self) -> None:
        assert parse_aria_text("\n  \nnot a list line\n- button [ref=e1]\n") == parse_aria_text("- button [ref=e1]")

    def test_empty_text_has_no_nodes(self) -> None:
        assert parse_aria_text("") == []


class TestBoxes:
    def test_a_native_box_becomes_a_tuple(self) -> None:
        (button,) = parse_aria_text('- button "Go" [ref=e1] [box=10,20,30,40]')

        assert button.box == (10, 20, 30, 40)
        assert button.attrs == ()

    @pytest.mark.parametrize("token", ["box=1,2,3", "box=a,b,c,d", "box="])
    def test_a_malformed_box_stays_an_attribute(self, token: str) -> None:
        (button,) = parse_aria_text(f'- button "Go" [ref=e1] [{token}]')

        assert button.box is None
        assert button.attrs == (token,)


class TestNothingIsConverted:
    @pytest.mark.parametrize(
        "text",
        ["yes", "~", "null", "1_000", "2024-01-01", "a = b", "<< merge", "0x1F", "- not a list", "key: value"],
    )
    def test_text_that_a_yaml_loader_would_rewrite_is_kept_verbatim(self, text: str) -> None:
        (node,) = parse_aria_text(f"- paragraph [ref=e1]: {text}")

        assert node.text_raw == text

    def test_a_line_of_an_unknown_shape_becomes_a_text_node(self) -> None:
        (node,) = parse_aria_text('- "quoted line with no role"')

        assert (node.role, node.text_raw) == ("text", '"quoted line with no role"')


class TestSingleQuotedKeys:
    """Lines as a real page wrote them: a key containing ": " is single-quoted as a whole."""

    def test_a_node_with_children_keeps_its_ref_name_and_state(self) -> None:
        (link,) = parse_aria_text("- 'link \"Q: A\" [ref=f1e522] [cursor=pointer]':\n  - /url: /qa")

        assert (link.role, link.name, link.ref, link.attrs) == ("link", "Q: A", "f1e522", ("cursor=pointer",))
        assert link.props == [("url", "/qa")]

    def test_a_leaf_without_a_colon_is_still_a_node(self) -> None:
        (image,) = parse_aria_text("- 'img \"Zelda: Ocarina of Time\" [ref=f1e2515]'")

        assert (image.role, image.name, image.ref, image.text_raw) == ("img", "Zelda: Ocarina of Time", "f1e2515", None)

    def test_inline_text_after_the_key_is_kept_as_written(self) -> None:
        (cell,) = parse_aria_text('- \'generic "Page: 131" [ref=e885]\': ": 131"')

        assert (cell.role, cell.name, cell.ref, cell.text_raw) == ("generic", "Page: 131", "e885", '": 131"')

    def test_a_doubled_quote_is_one_quote_and_a_name_escape_is_decoded(self) -> None:
        (link,) = parse_aria_text("- 'link \"Fiske''s \\\"Unendurable\\\": A Compendium\" [ref=e7]':")

        assert (link.name, link.ref) == ('Fiske\'s "Unendurable": A Compendium', "e7")

    def test_a_heading_level_survives_the_quoting(self) -> None:
        (heading,) = parse_aria_text("- 'heading \"Politics: the week\" [level=3] [ref=f1e536]':")

        assert (heading.name, heading.attrs, heading.ref) == ("Politics: the week", ("level=3",), "f1e536")

    def test_a_quoted_key_nests_like_any_other_line(self) -> None:
        (root,) = parse_aria_text("- list [ref=e1]:\n  - 'link \"A: B\" [ref=e2]':\n    - text: A: B")

        assert [child.ref for child in iter_nodes(root.children)] == ["e2", None]


class TestNames:
    def test_escapes_and_non_ascii_names_are_decoded(self) -> None:
        (button,) = parse_aria_text(r'- button "He said \"hi\" \u00e9 提交" [ref=e1]')

        assert button.name == 'He said "hi" é 提交'

    def test_a_name_may_contain_brackets_and_colons(self) -> None:
        (button,) = parse_aria_text('- button "[ref=e9]: x" [ref=e1]')

        assert (button.name, button.ref) == ("[ref=e9]: x", "e1")

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ('"plain"', "plain"),
            (r'"tab\tnew\nline"', "tab\tnew\nline"),
            (r'"\x41"', "A"),
            # JSON cannot spell `\x`, so the whole name is decoded escape by escape.
            (r'"\x41\u00e9\n\q"', "Aé\nq"),
            ("'it''s'", "it's"),
            ("bare", "bare"),
            ('"', '"'),
        ],
    )
    def test_decode_scalar_spells_the_string(self, raw: str, expected: str) -> None:
        assert decode_scalar(raw) == expected


class TestLabel:
    def test_the_accessible_name_is_the_label(self) -> None:
        (button,) = parse_aria_text('- button "Delete" [ref=e1]:\n  - text: ignored')

        assert node_label(button) == "Delete"

    def test_a_clickable_div_is_labelled_by_the_text_it_shows(self) -> None:
        (div,) = parse_aria_text("- generic [ref=e1] [cursor=pointer]: Delete account")

        assert node_label(div) == "Delete account"

    def test_the_text_under_the_node_is_joined_in_document_order(self) -> None:
        (div,) = parse_aria_text(
            '- generic [ref=e1] [cursor=pointer]:\n  - img "trash" [ref=e2]\n  - text: Delete\n  - generic [ref=e3]: now'
        )

        assert node_label(div) == "trash Delete now"

    def test_a_named_descendant_stands_for_its_own_content(self) -> None:
        (card,) = parse_aria_text(
            '- article [ref=e1]:\n  - link "Read more" [ref=e2]:\n    - text: hidden duplicate\n  - text: body'
        )

        assert node_label(card) == "Read more body"

    def test_the_value_of_an_input_is_never_a_label(self) -> None:
        (box,) = parse_aria_text("- textbox [ref=e1]: hunter2")
        (holder,) = parse_aria_text("- generic [ref=e1]:\n  - textbox [ref=e2]: hunter2\n  - text: Search")

        assert node_label(box) == ""
        assert node_label(holder) == "Search"

    def test_quoted_text_is_decoded_and_its_whitespace_collapsed(self) -> None:
        (div,) = parse_aria_text(r'- generic [ref=e1]: "a:  b\n  c"')

        assert node_label(div) == "a: b c"

    def test_the_label_is_bounded(self) -> None:
        (div,) = parse_aria_text("- generic [ref=e1]: " + "word " * 200)

        assert len(node_label(div)) == 200

    def test_a_node_that_shows_no_text_has_no_label(self) -> None:
        (div,) = parse_aria_text("- generic [ref=e1]:\n  - generic [ref=e2]")

        assert node_label(div) == ""


class TestIterNodes:
    def test_parents_come_before_their_children_in_document_order(self) -> None:
        roles = [node.role for node in iter_nodes(parse_aria_text(_PAGE))]

        assert roles == ["document", "heading", "list", "listitem", "link", "textbox"]

    def test_children_added_while_a_node_is_held_are_visited(self) -> None:
        (root,) = parse_aria_text("- list [ref=e1]")
        seen = []
        for node in iter_nodes([root]):
            seen.append(node.role)
            if node.role == "list":
                node.children.extend(parse_aria_text("- listitem [ref=e2]"))

        assert seen == ["list", "listitem"]
