"""Token budget of the snapshot text (Layer 4).

[INPUT]
(none)

[OUTPUT]
- CHARS_PER_TOKEN: how many characters the budget counts as one token
- DEFAULT_SECTION_WEIGHT: the weight of a line that sits in no landmark
- BudgetLine: one printed node (its text, the printed node it sits under, how much a reader with little room needs it)
- section_weight: what a landmark is worth to a reader who has room for part of the page
- line_weight: the weight of one line, given the weight of its section and whether it carries a ref
- fit_to_budget: which lines fit a character budget

[POS]
Decides what a token budget keeps of a page. It works on the lines that will be printed (after `compact`), so the
budget is spent on what the model reads, not on the wrappers the text leaves out. A line is worth the weight of its
section (the content a page exists for before the navigation and footers around it) and more when it carries a ref.
Lines are taken by weight, then by position; a line comes with the ancestors that give its indentation a meaning; a line
that does not fit is skipped so that a cheaper one further down can still be kept.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

CHARS_PER_TOKEN = 4

_SECTION_WEIGHTS: dict[str, float] = {
    "main": 2.0,
    "article": 2.0,
    "dialog": 2.0,
    "alertdialog": 2.0,
    "application": 2.0,
    "region": 2.0,
    "navigation": 0.2,
    "banner": 0.2,
    "contentinfo": 0.2,
    "complementary": 0.2,
}
DEFAULT_SECTION_WEIGHT = 1.0
_REF_BOOST = 1.5


@dataclass(frozen=True, slots=True)
class BudgetLine:
    """One printed node.

    Attributes:
        text: The node's line and the property lines under it, joined by newlines.
        parent: Index of the printed node this one is nested under (-1 for a top-level node).
        weight: How much a reader with room for part of the page needs this line.
    """

    text: str
    parent: int
    weight: float


def section_weight(role: str, inherited: float) -> float:
    """The weight of the section a node opens: a landmark's own, else the one of the section it sits in."""
    return _SECTION_WEIGHTS.get(role, inherited)


def line_weight(section: float, has_ref: bool) -> float:
    """What one line is worth: its section's weight, more when the model can act on it."""
    return section * _REF_BOOST if has_ref else section


def fit_to_budget(lines: Sequence[BudgetLine], max_chars: int) -> list[bool]:
    """Pick the lines of a page that fit `max_chars` characters (each line costs its text and a newline).

    Args:
        lines: The printed nodes in page order; a line's parent comes before it.
        max_chars: The character budget.

    Returns:
        One flag per line: whether it is kept.
    """
    kept = [False] * len(lines)
    remaining = max_chars
    for index in sorted(range(len(lines)), key=lambda i: (-lines[i].weight, i)):
        if remaining <= 0:
            break
        chain: list[int] = []
        cost = 0
        position = index
        while position >= 0 and not kept[position]:
            chain.append(position)
            cost += len(lines[position].text) + 1
            position = lines[position].parent
        if cost <= remaining:
            remaining -= cost
            for position in chain:
                kept[position] = True
    return kept
