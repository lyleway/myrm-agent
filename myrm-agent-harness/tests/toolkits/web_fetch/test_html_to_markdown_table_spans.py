"""Cell spans of the HTML-to-Markdown converter: the column grid, its budget and the rows it is laid out from."""

from __future__ import annotations

import random
import time

import pytest
from bs4 import BeautifulSoup, Tag

from myrm_agent_harness.toolkits.web_fetch.processing.html_to_markdown import HTML2Markdown
from myrm_agent_harness.toolkits.web_fetch.processing.html_to_markdown_helpers import (
    MAX_COLSPAN,
    MAX_ROWSPAN,
    parse_span,
    read_table_rows,
)
from myrm_agent_harness.toolkits.web_fetch.processing.markdown_table import (
    TableRow,
    lay_out_cells,
    render_markdown_table,
)

# A table as the tests write it down: per row its row group (None: a row of a nested table) and its cells, each
# (text, colspan, rowspan). ``_rows`` turns it into the converter's rows; ``_slot_model`` is the independent oracle.
TableSpec = list[tuple[int | None, list[tuple[str, int, int]]]]


def _convert(html: str) -> str:
    return HTML2Markdown().handle(html)


class TestSpanGrid:
    @pytest.mark.parametrize(
        ("html", "expected"),
        [
            pytest.param(
                "<table><tr><th rowspan='2'>Region</th><th colspan='2'>Shipping (EUR)</th></tr>"
                "<tr><th>Minimum</th><th>Maximum</th></tr><tr><td>EU</td><td>125</td><td></td></tr></table>",
                "|  |  |  |\n| --- | --- | --- |\n| Region | Shipping (EUR) |\n|  | Minimum | Maximum |\n| EU | 125 |  |\n",
                id="values-stay-under-their-column-headings",
            ),
            pytest.param(
                "<table><tr><td rowspan='3'>A</td><td>1</td></tr><tr><td>2</td></tr><tr><td>3</td></tr></table>",
                "|  |  |\n| --- | --- |\n| A | 1 |\n|  | 2 |\n|  | 3 |\n",
                id="rowspan-over-several-rows",
            ),
            pytest.param(
                "<table><tr><td colspan='2'>wide</td><td>c</td></tr><tr><td>a</td><td>b</td><td>c</td></tr></table>",
                "|  |  |  |\n| --- | --- | --- |\n| wide |  | c |\n| a | b | c |\n",
                id="colspan-at-the-row-start",
            ),
            pytest.param(
                "<table><tr><td>a</td><td colspan='2'>mid</td><td>d</td></tr></table>",
                "|  |  |  |  |\n| --- | --- | --- | --- |\n| a | mid |  | d |\n",
                id="colspan-in-the-row-middle",
            ),
            pytest.param(
                "<table><tr><td rowspan='2' colspan='2'>X</td><td>c</td></tr><tr><td>d</td></tr></table>",
                "|  |  |  |\n| --- | --- | --- |\n| X |  | c |\n|  |  | d |\n",
                id="rowspan-and-colspan-together",
            ),
            pytest.param(
                "<table><tr><td rowspan='2'>A</td><td>b</td></tr><tr><td>c</td></tr></table>",
                "|  |  |\n| --- | --- |\n| A | b |\n|  | c |\n",
                id="covered-position-at-the-row-start",
            ),
            pytest.param(
                "<table><tr><td>a</td><td colspan='2'>wide</td></tr><tr><td>1</td><td>2</td><td>3</td></tr></table>",
                "|  |  |  |\n| --- | --- | --- |\n| a | wide |\n| 1 | 2 | 3 |\n",
                id="colspan-at-the-row-end-adds-nothing",
            ),
            pytest.param(
                "<table><tr><td>a</td><td rowspan='2'>b</td></tr><tr><td>c</td></tr></table>",
                "|  |  |\n| --- | --- |\n| a | b |\n| c |\n",
                id="rowspan-at-the-row-end-adds-nothing",
            ),
            pytest.param(
                "<table><tr><td></td><td rowspan='2'>B</td></tr><tr><td>c</td></tr></table>",
                "|  |  |\n| --- | --- |\n|  | B |\n| c |\n",
                id="explicit-empty-cell-keeps-its-own-column",
            ),
            pytest.param(
                "<table><tr><td rowspan='2'>A</td><td rowspan='3'>B</td><td>C</td></tr><tr><td>D</td></tr>"
                "<tr><td>E</td><td>F</td></tr></table>",
                "|  |  |  |\n| --- | --- | --- |\n| A | B | C |\n|  |  | D |\n| E |  | F |\n",
                id="rowspans-of-different-length-in-one-row",
            ),
            pytest.param(
                "<table><thead><tr><th rowspan='3'>H</th><th>x</th></tr></thead>"
                "<tbody><tr><td>1</td><td>2</td></tr></tbody></table>",
                "| H | x |\n| --- | --- |\n| 1 | 2 |\n",
                id="rowspan-stops-at-the-end-of-thead",
            ),
            pytest.param(
                "<table><tbody><tr><td rowspan='2'>A</td><td>b</td></tr></tbody>"
                "<tbody><tr><td>c</td><td>d</td></tr></tbody></table>",
                "|  |  |\n| --- | --- |\n| A | b |\n| c | d |\n",
                id="rowspan-stops-at-the-end-of-tbody",
            ),
            pytest.param(
                "<table><tr><td rowspan='2'>A</td><td>b</td></tr><tbody><tr><td>c</td><td>d</td></tr></tbody></table>",
                "|  |  |\n| --- | --- |\n| A | b |\n| c | d |\n",
                id="rowspan-stops-at-the-end-of-the-implicit-group",
            ),
            pytest.param(
                "<table><tr><td rowspan='2'>A</td><td><table><tr><td colspan='2'>in</td><td>z</td></tr></table></td>"
                "</tr><tr><td>B</td></tr></table>",
                "|  |  |\n| --- | --- |\n| A |  |\n| in | z |\n|  | B |\n",
                id="nested-rows-stay-outside-the-grid-and-keep-its-spans-running",
            ),
            pytest.param(
                "<table><tr><td rowspan='2'>A</td><td>b</td></tr><tr></tr><tr><td>c</td></tr></table>",
                "|  |  |\n| --- | --- |\n| A | b |\n| c |\n",
                id="a-row-without-cells-still-counts-for-rowspan",
            ),
            pytest.param(
                "<table><tr><td rowspan='0'>A</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>",
                "|  |  |\n| --- | --- |\n| A | b |\n| c | d |\n",
                id="rowspan-zero-counts-as-one",
            ),
            pytest.param(
                "<table><tr><td colspan='1000'>a</td><td>b</td></tr></table>",
                "|  |  |\n| --- | --- |\n| a | b |\n",
                id="spans-beyond-the-budget-leave-the-table-as-written",
            ),
        ],
    )
    def test_cells_sit_in_the_columns_a_browser_puts_them_in(self, html: str, expected: str) -> None:
        assert _convert(html) == expected

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (None, 1),
            ("", 1),
            ("3", 3),
            ("+3", 3),
            (" \t\n3", 3),
            ("2px", 2),
            ("3.9", 3),
            ("1e3", 1),
            ("0", 1),
            ("000", 1),
            ("0000002", 2),
            ("0" * 5000 + "7", 7),
            ("-1", 1),
            ("-0", 1),
            ("x", 1),
            ("+", 1),
            ("1000", 1000),
            ("1001", 1000),
            ("9" * 5000, 1000),
        ],
    )
    def test_colspan_is_read_like_a_browser_and_clamped(self, raw: str | None, expected: int) -> None:
        assert parse_span(raw, MAX_COLSPAN) == expected

    @pytest.mark.parametrize(("raw", "expected"), [("2", 2), ("65534", 65534), ("65535", 65534), ("9" * 5000, 65534)])
    def test_rowspan_is_clamped_to_its_own_limit(self, raw: str, expected: int) -> None:
        assert parse_span(raw, MAX_ROWSPAN) == expected


def _rows(spec: TableSpec) -> list[TableRow]:
    return [
        TableRow(
            [text for text, _, _ in cells],
            {
                index: (colspan, rowspan)
                for index, (_, colspan, rowspan) in enumerate(cells)
                if colspan > 1 or rowspan > 1
            },
            group,
        )
        for group, cells in spec
    ]


class TestSpanBudget:
    def test_a_table_exactly_at_the_budget_is_laid_out(self) -> None:
        # 2 cells allow 3 * 2 + 64 = 70 covered positions; "a" covers 70 of them.
        rows = _rows([(1, [("a", 71, 1), ("b", 1, 1)])])

        assert lay_out_cells(rows) == [["a", *([""] * 70), "b"]]

    def test_one_covered_position_over_the_budget_leaves_the_table_as_written(self) -> None:
        rows = _rows([(1, [("a", 72, 1), ("b", 1, 1)])])

        assert lay_out_cells(rows) == [["a", "b"]]

    def test_rows_of_nested_tables_do_not_count_against_the_budget(self) -> None:
        rows = _rows([(1, [("a", 2, 1), ("b", 1, 1)]), *[(None, [("n", 1000, 1)])] * 3])

        assert lay_out_cells(rows) == [["a", "", "b"], ["n"], ["n"], ["n"]]

    @pytest.mark.timeout(30)
    @pytest.mark.parametrize(
        "row",
        [
            pytest.param("<td colspan='1000'>x</td>" * 2000, id="colspan"),
            pytest.param("<td rowspan='65534'>x</td><td>y</td></tr><tr>" * 2000, id="rowspan"),
        ],
    )
    def test_spans_beyond_the_budget_do_not_inflate_the_output(self, row: str) -> None:
        html = f"<table><tr>{row}</tr></table>"

        converted = _convert(html)

        assert converted.count("| x") >= 2000
        assert len(converted) <= len(html)


def _slot_model(spec: TableSpec) -> list[list[str]]:
    """The cell text of every output row from the HTML table model, worked out slot by slot, as an oracle."""
    own = [(group, cells) for group, cells in spec if group is not None]
    if sum(c * r - 1 for _, cells in own for _, c, r in cells) > 3 * sum(len(cells) for _, cells in own) + 64:
        return [[text for text, _, _ in cells] for _, cells in spec if cells]
    run_end = [0] * len(own)
    for y in range(len(own) - 1, -1, -1):
        same_group = y + 1 < len(own) and own[y + 1][0] == own[y][0]
        run_end[y] = run_end[y + 1] if same_group else y + 1
    slots: set[tuple[int, int]] = set()
    placed: list[dict[int, str]] = []
    for y, (_, cells) in enumerate(own):
        at: dict[int, str] = {}
        x = 0
        for text, colspan, rowspan in cells:
            while (x, y) in slots:
                x += 1
            slots.update((x + dx, y + dy) for dy in range(min(rowspan, run_end[y] - y)) for dx in range(colspan))
            at[x] = text
            x += colspan
        placed.append(at)
    result: list[list[str]] = []
    own_index = 0
    for group, cells in spec:
        if group is None:
            if cells:
                result.append([text for text, _, _ in cells])
            continue
        at = placed[own_index]
        own_index += 1
        if at:
            result.append([at.get(x, "") for x in range(max(at) + 1)])
    return result


def _random_spec(rng: random.Random, *, nested: bool) -> TableSpec:
    spec: TableSpec = []
    group = 1
    for r in range(rng.randint(1, 9)):
        if rng.random() < 0.3:
            group = rng.randint(1, 3)
        cells = [
            (f"r{r}c{c}" if rng.random() < 0.9 else "", rng.choice((1, 1, 1, 2, 3)), rng.choice((1, 1, 1, 2, 4)))
            for c in range(rng.randint(0, 5))
        ]
        spec.append((None if nested and rng.random() < 0.1 else group, cells))
    return spec


class TestSpanGridAgainstTheSlotModel:
    def test_layout_matches_the_slot_model_on_random_tables(self) -> None:
        rng = random.Random(20261215)

        for _ in range(1500):
            spec = _random_spec(rng, nested=True)
            assert lay_out_cells(_rows(spec)) == _slot_model(spec), spec

    def test_converted_html_matches_the_slot_model_on_random_flat_tables(self) -> None:
        rng = random.Random(20261216)
        # Group 1 is rows written straight under <table> (the implicit group); 2 and 3 are explicit row groups.
        wrappers = {1: "", 2: "tbody", 3: "tfoot"}
        # Several spellings of each span; the ones for 1 are values a browser also reads as 1.
        spelled = {1: ("1", "0", "-1", "x", ""), 2: ("2", "+2", " 2 ", "2px"), 3: ("3", "03"), 4: ("4",)}
        checked = 0

        for _ in range(600):
            spec = _random_spec(rng, nested=False)
            if not any(cells for _, cells in spec):
                continue
            html = "<table>"
            for index, (group, cells) in enumerate(spec):
                wrapper = wrappers[group or 1]
                starts = bool(wrapper) and (index == 0 or spec[index - 1][0] != group)
                ends = bool(wrapper) and (index + 1 == len(spec) or spec[index + 1][0] != group)
                row = "".join(
                    f"<td colspan='{rng.choice(spelled[colspan])}' rowspan='{rng.choice(spelled[rowspan])}'>{text}</td>"
                    for text, colspan, rowspan in cells
                )
                html += (f"<{wrapper}>" if starts else "") + f"<tr>{row}</tr>" + (f"</{wrapper}>" if ends else "")
            expected = render_markdown_table(_slot_model(spec), has_header=False).strip() + "\n"

            assert _convert(html + "</table>") == expected, html
            checked += 1

        assert checked > 500


class TestRowOwnership:
    @staticmethod
    def _read(html: str) -> list[TableRow]:
        table = BeautifulSoup(html, "html.parser").find("table")
        assert isinstance(table, Tag)
        return read_table_rows(table, lambda cell: cell.get_text())

    def test_rows_of_a_nested_table_are_listed_without_a_group(self) -> None:
        rows = self._read("<table><tr><td>a<table><tr><td>b</td></tr></table></td></tr><tr><td>c</td></tr></table>")

        assert [row.group is None for row in rows] == [False, True, False]
        assert rows[0].group == rows[2].group

    def test_every_row_group_and_the_implicit_group_are_told_apart(self) -> None:
        rows = self._read(
            "<table><thead><tr><th>h</th></tr></thead><tbody><tr><td>1</td></tr><tr><td>2</td></tr></tbody>"
            "<tfoot><tr><td>f</td></tr></tfoot><tr><td>bare</td></tr></table>"
        )

        assert rows[1].group == rows[2].group
        assert len({row.group for row in rows}) == 4

    def test_only_td_and_th_children_of_a_row_are_cells(self) -> None:
        rows = self._read("<table><tr>text<td>a</td><span>s</span><th>b</th></tr></table>")

        assert rows[0].cells == ["a", "b"]

    def test_a_row_without_cells_is_kept_and_only_cells_that_span_are_listed_in_spans(self) -> None:
        rows = self._read(
            "<table><tr></tr><tr><td colspan='2' rowspan='3'>x</td><th>y</th><td colspan='1'>z</td>"
            "<td rowspan='2'>w</td></tr></table>"
        )

        assert rows[0].cells == []
        assert rows[1].cells == ["x", "y", "z", "w"]
        assert rows[1].spans == {0: (2, 3), 3: (1, 2)}

    @pytest.mark.timeout(120)
    def test_rows_that_are_never_closed_are_placed_in_linear_time(self) -> None:
        """Every row sits one level deeper than the one before, so walking up to the table per row would be quadratic."""
        rows = 20_000
        html = "<table>" + "<tr><td>a<td>b" * rows + "</table>"
        started = time.process_time()

        converted = _convert(html)
        elapsed = time.process_time() - started

        assert converted.count("| ab |") == rows
        assert elapsed < 10.0, f"{rows} never-closed rows took {elapsed:.1f}s"
