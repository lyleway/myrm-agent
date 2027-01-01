"""Browser-facing text of a datetime read back from SQLite.

[INPUT]
- myrm_agent_harness.api::as_utc (POS: the one UTC normalization a stored time goes through)

[OUTPUT]
- utc_iso: a stored datetime as ISO text that names its UTC offset, for a JSON body

[POS]
SQLite returns every datetime without a zone, and the browser reads offset-less text as the viewer's own clock, so a
value sent to the browser always names its UTC offset.
"""

from __future__ import annotations

from datetime import datetime

from myrm_agent_harness.api import as_utc


def utc_iso(moment: datetime | None) -> str | None:
    """``moment`` as ISO text that names its UTC offset, or ``None`` for no moment."""
    return None if moment is None else as_utc(moment).isoformat()
