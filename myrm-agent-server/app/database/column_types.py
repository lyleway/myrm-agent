"""Column types shared by the database models.

[INPUT]
- app.core.utils.time_utils::as_utc (POS: the one UTC normalisation the server uses for stored times)

[OUTPUT]
- UtcDateTime: a timezone-aware datetime column, stored as UTC and read back with its UTC offset

[POS]
Time columns of the database models. Readers and writers get aware UTC datetimes without converting them themselves.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

from app.core.utils.time_utils import as_utc


class UtcDateTime(TypeDecorator[datetime]):
    """A timezone-aware datetime stored as UTC and read back with its UTC offset.

    SQLite keeps only the wall-clock digits and returns naive values, so a zoned value written raw would be stored as its
    local wall-clock time. Both directions normalise to UTC here: the stored digits are the instant the value names, and
    every read carries the offset. A naive value is read as UTC.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else as_utc(value)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else as_utc(value)
