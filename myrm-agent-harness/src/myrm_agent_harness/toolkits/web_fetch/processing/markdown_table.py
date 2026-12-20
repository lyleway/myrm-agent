"""Markdown table layout for converted HTML tables.

[INPUT]
- (none)

[OUTPUT]
- TableRow: The converted cells of one ``<tr>``, which of them span several columns or rows, and the row group they are laid out in (none for a row of a nested table)
- lay_out_cells: Puts every cell in the column a browser puts it in, filling covered positions that a later cell follows with empty cells; a table whose spans cover implausibly many positions is laid out as written
- render_markdown_table: Lays converted table rows out as a Markdown table block; the header and delimiter lines span the widest row, body rows keep their own cells, and a table without a header gets a blank one

[POS]
Output side of HTML table conversion: html_to_markdown extracts and converts the cells, this module places and lays them out.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

# Empty cells added for covered positions are capped per table: one ``colspan="1000"`` cell must not turn a table of
# thousands of cells into millions of empty ones. A table whose spans cover more positions than this many per own cell
# (plus a floor for small tables) is laid out as written, and the estimate is made before any grid is built.
_COVERED_PER_CELL = 3
_COVERED_FLOOR = 64


class TableRow(NamedTuple):
    """The converted cells of one ``<tr>``, the spans among them, and the row group they are laid out in.

    ``spans`` maps the index of a cell to its ``(colspan, rowspan)``; a cell that spans nothing is not listed, so a
    table without spans costs no more than its text. ``group`` identifies the ``thead``/``tbody``/``tfoot`` the row
    belongs to, or the table itself when it sits in none; ``None`` marks a row of a nested table, which is listed with
    the rows of this table but is not part of its grid.
    """

    cells: list[str]
    spans: dict[int, tuple[int, int]]
    group: int | None


def lay_out_cells(rows: Sequence[TableRow]) -> list[list[str]]:
    """Return the cell text of every row that has cells, each cell in the column a browser puts it in.

    A cell sits in the first column from the left that no cell from an earlier row covers; a ``rowspan`` reaches down to
    the end of its row group at most. A covered position that a later cell of the row follows becomes an empty cell so
    that cell keeps its column. Covered positions at the end of a row are left out because the renderer pads short rows.
    Rows of a nested table keep their cells as written and neither use nor change the grid. A table that needs no
    placement is returned as it is: the rows are not copied and must not be modified.
    """
    own_cells = covered = 0
    for row in rows:
        if row.group is not None:
            own_cells += len(row.cells)
            covered += sum(colspan * rowspan - 1 for colspan, rowspan in row.spans.values())
    if covered == 0 or covered > _COVERED_PER_CELL * own_cells + _COVERED_FLOOR:
        return [row.cells for row in rows if row.cells]

    laid_out: list[list[str]] = []
    group: int | None = None
    # Column -> rows (this one included) it stays covered by a cell that started in an earlier row of the group.
    covered_rows: dict[int, int] = {}
    for row in rows:
        if row.group is None:
            if row.cells:
                laid_out.append(row.cells)
            continue
        if row.group != group:
            group, covered_rows = row.group, {}
        texts: list[str] = []
        following = {col: left - 1 for col, left in covered_rows.items() if left > 1}
        column = 0
        for index, text in enumerate(row.cells):
            colspan, rowspan = row.spans.get(index, (1, 1))
            while column in covered_rows:
                column += 1
            texts.extend([""] * (column - len(texts)))
            texts.append(text)
            if rowspan > 1:
                for col in range(column, column + colspan):
                    # A cell that overlaps a covered column (a malformed table) must not shorten the older cover.
                    following[col] = max(following.get(col, 0), rowspan - 1)
            column += colspan
        covered_rows = following
        if texts:
            laid_out.append(texts)
    return laid_out


def render_markdown_table(rows: list[list[str]], *, has_header: bool) -> str:
    """Render *rows* as a Markdown table block.

    *rows* must be non-empty and every row must hold at least one cell. The header and delimiter lines span the widest
    row; a body row keeps the cells it has and the Markdown renderer fills in the rest as empty cells. Padding every
    row to the widest would make the output grow with rows times the widest row, which a page can inflate with one
    wide row and many short ones. Markdown tables need a header line, so a table without a header row gets a blank one.
    """
    width = max(len(row) for row in rows)
    header, body = (rows[0], rows[1:]) if has_header else ([], rows)
    header = [*header, *([""] * (width - len(header)))]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
        *("| " + " | ".join(row) + " |" for row in body),
    ]
    return "\n\n" + "\n".join(lines) + "\n\n"
