"""The time fields of the memory models read back in UTC from every input form; a value with no UTC form is refused.

The validators run after pydantic has read the input, so a naive ISO string and a naive datetime take the same path.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import BaseModel, ValidationError

from myrm_agent_harness.toolkits.memory.types import ProfileEntry, SemanticMemory
from myrm_agent_harness.toolkits.memory.types.base import MemoryLifecycle
from myrm_agent_harness.toolkits.memory.types.enums import MemoryTier

_EAST_8 = timezone(timedelta(hours=8))

_MODELS = [
    pytest.param(SemanticMemory, {"content": "fact"}, "created_at", id="semantic-memory"),
    pytest.param(ProfileEntry, {"key": "timezone", "value": "UTC+8"}, "created_at", id="profile-entry"),
    pytest.param(MemoryLifecycle, {"tier": MemoryTier.L1}, "evaporated_at", id="lifecycle"),
]

_FOUR_INPUTS = [
    pytest.param(datetime(2026, 1, 1, 8, 0), datetime(2026, 1, 1, 8, 0, tzinfo=UTC), id="naive-datetime"),
    pytest.param(
        datetime(2026, 1, 1, 8, 0, tzinfo=_EAST_8), datetime(2026, 1, 1, 0, 0, tzinfo=UTC), id="east-8-datetime"
    ),
    pytest.param("2026-01-01T08:00:00", datetime(2026, 1, 1, 8, 0, tzinfo=UTC), id="naive-text"),
    pytest.param("2026-01-01T08:00:00+08:00", datetime(2026, 1, 1, 0, 0, tzinfo=UTC), id="east-8-text"),
]


@pytest.mark.parametrize(("model", "payload", "field"), _MODELS)
@pytest.mark.parametrize(("value", "expected"), _FOUR_INPUTS)
def test_a_time_field_reads_back_in_utc_from_any_input_form(
    model: type[BaseModel], payload: dict[str, object], field: str, value: object, expected: datetime
) -> None:
    result: datetime = getattr(model.model_validate({**payload, field: value}), field)

    assert result == expected
    assert result.utcoffset() == timedelta(0)


@pytest.mark.parametrize(("model", "payload", "field"), _MODELS)
def test_a_value_with_no_utc_form_is_a_validation_error(
    model: type[BaseModel], payload: dict[str, object], field: str
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({**payload, field: "9999-12-31T23:59:59-08:00"})
