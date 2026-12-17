"""A message DTO's times read back as the instants they name.

SQLite hands a ``DateTime(timezone=True)`` column back without an offset: the UTC wall clock the app wrote. A reader that
takes such a value for the host's local time lands a whole zone off, and every reader would have to remember that the
value is UTC. The DTO is the one place every message read passes through, so it turns each form of ``sent_at`` and
``created_at`` into an aware UTC instant there. Every test runs with the process clock at UTC+8, so a time without an
offset that is read as the host's local time comes back eight hours off, on a UTC host too.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.database.dto.message import MessageDTO
from app.database.models.chat import Message
from tests.support.host_clock import pin_host_clock_to_utc_plus_8

_INSTANT = datetime(2026, 4, 17, 12, 30, 45, tzinfo=UTC)
_PLUS_EIGHT = timezone(timedelta(hours=8))
_OTHER_INSTANT = datetime(2026, 4, 17, 13, 0, 0, tzinfo=UTC)

_STORED_FORMS = [
    pytest.param(datetime(2026, 4, 17, 12, 30, 45), _INSTANT, id="driver-naive-datetime"),
    pytest.param("2026-04-17T12:30:45", _INSTANT, id="naive-iso-text"),
    pytest.param("2026-04-17 12:30:45", _INSTANT, id="database-default-text"),
    pytest.param("2026-04-17 12:30:45.250000", _INSTANT.replace(microsecond=250_000), id="database-text-microseconds"),
    pytest.param("2026-04-17T20:30:45+08:00", _INSTANT, id="offset-text"),
    pytest.param("2026-04-17T12:30:45Z", _INSTANT, id="zulu-text"),
    pytest.param(_INSTANT, _INSTANT, id="aware-utc-datetime"),
    pytest.param(datetime(2026, 4, 17, 20, 30, 45, tzinfo=_PLUS_EIGHT), _INSTANT, id="offset-datetime"),
]


@pytest.fixture(autouse=True)
def _host_clock_at_utc_plus_8() -> Iterator[None]:
    """Run every test here with the process clock at UTC+8, so a time read as the host's local time is eight hours off."""
    with pin_host_clock_to_utc_plus_8():
        yield


def _dto(**times: object) -> MessageDTO:
    fields: dict[str, object] = {
        "id": "msg-1",
        "chat_id": "chat-1",
        "role": "user",
        "content": "hello",
        "sent_at": _OTHER_INSTANT,
        "sent_timezone": "Asia/Shanghai",
        "created_at": _OTHER_INSTANT,
    }
    return MessageDTO.model_validate({**fields, **times})


@pytest.mark.parametrize("field", ["sent_at", "created_at"])
@pytest.mark.parametrize(("stored", "expected"), _STORED_FORMS)
def test_a_time_in_any_stored_form_reads_as_the_utc_instant_it_names(field: str, stored: object, expected: datetime) -> None:
    value: datetime = getattr(_dto(**{field: stored}), field)

    assert value == expected
    assert value.utcoffset() == timedelta(0)


def test_a_time_that_is_no_time_is_still_rejected() -> None:
    with pytest.raises(ValueError, match="created_at"):
        _dto(created_at="yesterday")


def test_a_row_read_back_from_sqlite_reads_as_the_utc_wall_clock_it_holds() -> None:
    row = Message(
        id="msg-1",
        chat_id="chat-1",
        role="assistant",
        content="hello",
        extra_data=None,
        sent_at=datetime(2026, 4, 17, 12, 30, 45),
        sent_timezone="Asia/Shanghai",
        created_at=datetime(2026, 4, 17, 12, 30, 46),
        sibling_group_id=None,
        is_active=True,
    )

    dto = MessageDTO.model_validate(row)

    assert dto.sent_at == _INSTANT
    assert dto.created_at == _INSTANT + timedelta(seconds=1)
    assert dto.sent_at.utcoffset() == dto.created_at.utcoffset() == timedelta(0)


def test_a_dto_dumps_its_times_with_an_offset() -> None:
    dumped = _dto(created_at=datetime(2026, 4, 17, 12, 30, 45)).model_dump(mode="json")

    assert dumped["created_at"] == "2026-04-17T12:30:45Z"
