"""The window size a host hands to a terminal is checked before it reaches the operating system."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.terminal import MAX_TERMINAL_DIMENSION, TerminalSize


def test_a_terminal_is_eighty_by_twenty_four_unless_told_otherwise() -> None:
    assert TerminalSize() == TerminalSize(columns=80, rows=24)


@pytest.mark.parametrize("columns", [0, -1, MAX_TERMINAL_DIMENSION + 1, 65536])
def test_a_column_count_outside_the_supported_range_is_refused(columns: int) -> None:
    with pytest.raises(ValueError, match="columns"):
        TerminalSize(columns=columns)


@pytest.mark.parametrize("rows", [0, -1, MAX_TERMINAL_DIMENSION + 1, 65536])
def test_a_row_count_outside_the_supported_range_is_refused(rows: int) -> None:
    with pytest.raises(ValueError, match="rows"):
        TerminalSize(rows=rows)


def test_the_bounds_themselves_are_accepted() -> None:
    assert TerminalSize(columns=1, rows=1).columns == 1
    assert TerminalSize(columns=MAX_TERMINAL_DIMENSION, rows=MAX_TERMINAL_DIMENSION).rows == MAX_TERMINAL_DIMENSION
