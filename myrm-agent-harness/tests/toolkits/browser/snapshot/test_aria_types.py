"""Where an element sits in the viewport, as a word the model can use: a 3x3 grid by the box's centre."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.browser.snapshot.aria_types import BBox, calculate_semantic_position


def _box(center_x: int, center_y: int, *, viewport: tuple[int, int] = (1920, 1080)) -> BBox:
    return BBox(
        x=0,
        y=0,
        width=100,
        height=50,
        centerX=center_x,
        centerY=center_y,
        viewport_x=0,
        viewport_y=0,
        viewport_width=viewport[0],
        viewport_height=viewport[1],
    )


@pytest.mark.parametrize(
    ("center_x", "center_y", "expected"),
    [
        (200, 150, "at top-left"),
        (960, 150, "at top"),
        (1600, 150, "at top-right"),
        (200, 540, "at left"),
        (960, 540, "at center"),
        (1600, 540, "at right"),
        (200, 900, "at bottom-left"),
        (960, 900, "at bottom"),
        (1600, 900, "at bottom-right"),
    ],
)
def test_each_cell_of_the_grid_has_its_own_word(center_x: int, center_y: int, expected: str) -> None:
    assert calculate_semantic_position(_box(center_x, center_y)) == expected


@pytest.mark.parametrize(
    ("center_x", "center_y", "expected"),
    [
        (633, 356, "at top-left"),
        (634, 357, "at center"),
        (1286, 723, "at center"),
        (1287, 724, "at bottom-right"),
    ],
)
def test_the_cells_change_at_a_third_and_two_thirds_of_the_viewport(
    center_x: int, center_y: int, expected: str
) -> None:
    assert calculate_semantic_position(_box(center_x, center_y)) == expected


def test_the_grid_follows_the_viewport_size() -> None:
    assert calculate_semantic_position(_box(50, 50, viewport=(100, 100))) == "at center"
    assert calculate_semantic_position(_box(1920, 1080, viewport=(3840, 2160))) == "at center"
