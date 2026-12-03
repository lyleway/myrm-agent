"""Slot values a caller types are rejected with a specific reason before any job is produced.

[POS]
Input validation of the cron blueprint registry: slots the blueprint does not declare, and the numeric bounds of the
simple financial monitor.
"""

from __future__ import annotations

import pytest

from app.core.cron.blueprints import BlueprintFillError, fill_blueprint


def test_undeclared_slot_is_rejected_and_the_declared_ones_are_named() -> None:
    with pytest.raises(BlueprintFillError, match=r"unknown slot\(s\): colour.*weekdays"):
        fill_blueprint("morning_briefing", {"colour": "red"})


@pytest.mark.parametrize(
    ("bound", "reason"),
    [("abc", "must be a number"), ("0", "must be > 0"), ("-5", "must be > 0")],
)
def test_financial_bound_must_be_a_positive_number(bound: str, reason: str) -> None:
    with pytest.raises(BlueprintFillError, match=f"lower_bound {reason}"):
        fill_blueprint("financial_monitor_simple", {"lower_bound": bound})
