"""``as_utc`` gives a time its UTC form: a naive one is read as UTC, an aware one keeps its instant."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from myrm_agent_harness.utils.time_utils import as_utc

_EAST_8 = timezone(timedelta(hours=8))
_WEST_8 = timezone(timedelta(hours=-8))


def test_a_naive_time_is_read_as_utc_without_moving_its_wall_clock() -> None:
    result = as_utc(datetime(2026, 1, 1, 8, 0))

    assert result == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    assert result.utcoffset() == timedelta(0)


def test_an_aware_time_keeps_its_instant_and_takes_the_utc_offset() -> None:
    result = as_utc(datetime(2026, 1, 1, 8, 0, tzinfo=_EAST_8))

    assert result == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert result.utcoffset() == timedelta(0)


def test_a_utc_time_is_returned_as_it_is() -> None:
    moment = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)

    assert as_utc(moment) == moment


@pytest.mark.parametrize(
    "moment", [datetime(1, 1, 1, 0, 0, tzinfo=_EAST_8), datetime(9999, 12, 31, 23, 59, 59, tzinfo=_WEST_8)]
)
def test_a_calendar_extreme_with_no_utc_form_raises_value_error(moment: datetime) -> None:
    with pytest.raises(ValueError, match="cannot be expressed in UTC"):
        as_utc(moment)
