"""The user's current local time, appended to a realtime voice session's instructions.

[INPUT]
- zoneinfo (POS: IANA time zone database)

[OUTPUT]
- with_session_clock: the instructions followed by the current local time in the zone the client reports

[POS]
Voice-layer SSOT for the clock a realtime session knows about. OpenAI Realtime and Gemini Live both fix their
instructions when the session is created, so this is the only place a voice model can learn the date. The chat path
tags every message with the time instead; a voice session has no per-message hook.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _zone(timezone_name: str | None) -> ZoneInfo | None:
    """The IANA zone the client named, or None when it named none or one the database does not have."""
    name = (timezone_name or "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def with_session_clock(instructions: str | None, timezone_name: str | None, *, now: datetime | None = None) -> str | None:
    """``instructions`` followed by the current local time in ``timezone_name``.

    A realtime model has no clock, so without this line "tomorrow at nine" is a guess at the date. A missing or
    unknown zone leaves the instructions as they are: a clock in the wrong zone is worse than none, and the model is
    then left with relative times (``minutes_later``) only.
    """
    zone = _zone(timezone_name)
    if zone is None:
        return instructions
    local = (now or datetime.now(UTC)).astimezone(zone)
    clock = (
        f"Current time: {local.isoformat(timespec='seconds')} ({zone.key}). "
        "Resolve the dates and times the user mentions from it; a schedule_time you pass must carry its UTC offset."
    )
    return f"{instructions}\n\n{clock}" if instructions else clock
