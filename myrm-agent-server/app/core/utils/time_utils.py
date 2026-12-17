"""UTC normalization for datetimes read back from SQLite.

[INPUT]
- (none)

[OUTPUT]
- as_utc: a datetime as an aware UTC value
- utc_iso: a stored datetime as ISO text that names its UTC offset, for a JSON body

[POS]
SQLite returns every datetime without a zone, while the app writes UTC. Comparing a stored value with ``datetime.now(UTC)``
or with another zoned value needs it normalized first, and a value sent to a browser needs its offset named: the browser reads
offset-less text as the viewer's own clock.
"""

from __future__ import annotations

from datetime import datetime, timezone


def as_utc(moment: datetime) -> datetime:
    """``moment`` as an aware UTC value; a naive one is already UTC, because the app only stores UTC."""
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def utc_iso(moment: datetime | None) -> str | None:
    """``moment`` as ISO text that names its UTC offset, or ``None`` for no moment."""
    return None if moment is None else as_utc(moment).isoformat()
