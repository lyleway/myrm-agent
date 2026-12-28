"""A stored or received time beyond the UTC calendar is unreadable, and each reader falls back instead of raising.

Converting such a time to UTC overflows, and the harness ``as_utc`` reports it as ``ValueError``. Each reader already
has a fallback for an unreadable time, so the conversion sits inside the same guard: one bad row cannot break the page
or the job that reads it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from app.core.notifications.approval_card import _minutes_left
from app.services.instance_archive.auto_backup.store import _moment as backup_store_moment
from app.services.memory.archive.restore.archive_restore_common import parse_datetime_or_none
from app.services.memory.backup.remote_sync.state import _moment as remote_sync_moment
from app.services.memory.backup.remote_sync.storage.webdav import _modified_time

_BEYOND_UTC = "9999-12-31T23:59:59-05:00"
_EAST_8 = timezone(timedelta(hours=8))


def test_a_draft_deadline_beyond_the_utc_calendar_has_no_minutes_left() -> None:
    assert _minutes_left(_BEYOND_UTC) is None


def test_a_draft_deadline_with_an_offset_counts_minutes_from_now() -> None:
    minutes = _minutes_left("2099-01-01T08:00:00+08:00")

    assert minutes is not None
    assert minutes > 0


def test_a_backup_timestamp_beyond_the_utc_calendar_is_unreadable() -> None:
    assert backup_store_moment(_BEYOND_UTC) is None
    assert remote_sync_moment(_BEYOND_UTC) is None


def test_a_backup_timestamp_with_an_offset_is_read_as_the_same_instant_in_utc() -> None:
    expected = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    assert backup_store_moment("2026-01-01T08:00:00+08:00") == expected
    assert remote_sync_moment("2026-01-01T08:00:00+08:00") == expected


def test_an_archived_time_beyond_the_utc_calendar_is_unreadable() -> None:
    assert parse_datetime_or_none(_BEYOND_UTC) is None
    assert parse_datetime_or_none(datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-5)))) is None


def test_an_archived_time_with_an_offset_is_read_as_the_same_instant_in_utc() -> None:
    assert parse_datetime_or_none("2026-01-01T08:00:00+08:00") == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert parse_datetime_or_none(datetime(2026, 1, 1, 8, 0, tzinfo=_EAST_8)) == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def test_a_listed_modification_time_beyond_the_utc_calendar_is_the_time_of_the_listing() -> None:
    before = datetime.now(UTC)

    modified = _modified_time("Fri, 31 Dec 9999 23:59:59 -0500")

    assert modified.utcoffset() == timedelta(0)
    assert before <= modified <= datetime.now(UTC)
