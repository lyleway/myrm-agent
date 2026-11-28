"""What a token budget keeps of a page: the lines the model needs most, each with the ancestors that give it a place."""

from __future__ import annotations

from myrm_agent_harness.toolkits.browser.snapshot.aria_budget import (
    DEFAULT_SECTION_WEIGHT,
    BudgetLine,
    fit_to_budget,
    line_weight,
    section_weight,
)


def _line(text: str, *, parent: int = -1, weight: float = 1.0) -> BudgetLine:
    return BudgetLine(text, parent, weight)


def _cost(lines: list[BudgetLine], kept: list[bool]) -> int:
    return sum(len(line.text) + 1 for line, keep in zip(lines, kept, strict=True) if keep)


class TestFitToBudget:
    def test_everything_is_kept_when_it_fits(self) -> None:
        lines = [_line("aaaa"), _line("bbbb", parent=0)]

        assert fit_to_budget(lines, 100) == [True, True]

    def test_an_empty_page_keeps_nothing(self) -> None:
        assert fit_to_budget([], 10) == []

    def test_no_room_keeps_nothing(self) -> None:
        assert fit_to_budget([_line("a")], 0) == [False]

    def test_a_line_costs_its_text_and_a_newline(self) -> None:
        lines = [_line("12345"), _line("12345")]

        assert fit_to_budget(lines, 11) == [True, False]
        assert fit_to_budget(lines, 12) == [True, True]

    def test_the_heaviest_lines_come_first_and_a_tie_goes_to_the_earlier_line(self) -> None:
        lines = [_line("aa", weight=1.0), _line("bb", weight=3.0), _line("cc", weight=3.0), _line("dd", weight=2.0)]

        assert fit_to_budget(lines, 6) == [False, True, True, False]

    def test_a_kept_line_brings_the_ancestors_that_give_it_its_place(self) -> None:
        lines = [_line("root", weight=0.1), _line("middle", parent=0, weight=0.1), _line("leaf", parent=1, weight=5.0)]

        assert fit_to_budget(lines, 17) == [True, True, True]

    def test_a_line_that_cannot_pay_for_its_ancestors_is_left_out(self) -> None:
        lines = [_line("root", weight=0.1), _line("middle", parent=0, weight=0.1), _line("leaf", parent=1, weight=5.0)]

        assert fit_to_budget(lines, 16) == [True, True, False]

    def test_a_line_that_does_not_fit_is_skipped_so_that_a_cheaper_one_after_it_is_kept(self) -> None:
        lines = [
            _line("a" * 20, weight=3.0),
            _line("b" * 4, weight=2.0),
            _line("c" * 40, weight=1.0),
            _line("dd", weight=0.5),
        ]

        assert fit_to_budget(lines, 30) == [True, True, False, True]

    def test_what_is_kept_never_costs_more_than_the_budget_and_never_loses_an_ancestor(self) -> None:
        lines = [
            _line(f"line {index}" * (index % 4 + 1), parent=(index - 1) // 3 if index else -1, weight=1 + index % 5)
            for index in range(60)
        ]

        for budget in range(0, 700, 7):
            kept = fit_to_budget(lines, budget)
            assert _cost(lines, kept) <= budget
            assert all(kept[line.parent] for line, keep in zip(lines, kept, strict=True) if keep and line.parent >= 0)


class TestWeights:
    def test_a_landmark_sets_the_weight_of_what_is_inside_it(self) -> None:
        assert section_weight("main", DEFAULT_SECTION_WEIGHT) > DEFAULT_SECTION_WEIGHT
        assert section_weight("navigation", DEFAULT_SECTION_WEIGHT) < DEFAULT_SECTION_WEIGHT
        assert section_weight("button", 0.2) == 0.2

    def test_a_ref_makes_a_line_weigh_more(self) -> None:
        assert line_weight(1.0, True) > line_weight(1.0, False)

    def test_the_page_is_read_before_the_chrome_around_it(self) -> None:
        main_text = line_weight(section_weight("main", DEFAULT_SECTION_WEIGHT), False)
        navigation_link = line_weight(section_weight("navigation", DEFAULT_SECTION_WEIGHT), True)
        loose_text = line_weight(DEFAULT_SECTION_WEIGHT, False)

        assert main_text > loose_text > navigation_link
