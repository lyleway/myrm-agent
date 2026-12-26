"""UTC normalization for a time that crosses a boundary: a store, a wire payload, or user text.

[INPUT]
None (pure stdlib: datetime)

[OUTPUT]
- as_utc: a datetime as an aware UTC value; a naive value is read as UTC, an aware value is converted to UTC

[POS]
Each boundary that reads a time needs one rule for a value without a zone and one for a value with a zone. The storage
contract writes UTC, so a naive value is UTC; an aware value keeps its instant and changes only its offset. A calendar
extreme that cannot be converted raises ValueError, the error a malformed string already raises, so every caller's
bad-input path handles it without a second case.
"""

from __future__ import annotations

from datetime import UTC, datetime


def as_utc(moment: datetime) -> datetime:
    """``moment`` as an aware UTC value: a naive one is read as UTC, an aware one is converted."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    try:
        return moment.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"datetime {moment.isoformat()} cannot be expressed in UTC") from exc
