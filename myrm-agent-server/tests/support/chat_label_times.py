"""What the chat page prints under each message, and the clock the viewer's zone puts there.

[INPUT]
- tests.support.chrome_mcp_e2e::http_json (POS: loopback JSON helper behind the E2E effect guard)

[OUTPUT]
- SHOWN_LABELS_JS: reads the label under each message and its tooltip, with the zone the page runs in
- stored_message_moments(): the instant of every message the messages route lists for a chat, oldest first
- assert_label_shows_viewer_clock(): a label holds the clock the viewer's zone reads at an instant and, off UTC, not the UTC clock

[POS]
Label checks shared by the Chrome E2E nodes that read message times off the page: one over a chat seeded with pinned times, one over
a chat a real model turn wrote. The expected clock comes from the stored instant and the pinned zone, never from the host's zone.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from tests.support.chrome_mcp_e2e import http_json

# What the page shows for one message: the label under it and its tooltip.
SHOWN_LABELS_JS = """(() => {
  const labels = Array.from(document.querySelectorAll('span.select-none[title]'))
    .filter((el) => el.className.includes('text-muted-foreground/60'));
  return {
    ready: labels.length >= 2,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    shown: labels.map((el) => ({ label: (el.textContent || '').trim(), title: el.getAttribute('title') || '' })),
  };
})()"""


def stored_message_moments(api_url: str, chat_id: str) -> list[datetime]:
    """The instant of every message ``/messages`` lists for the chat, oldest first, each with the UTC offset the client reads."""
    body = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/messages")
    assert isinstance(body, dict), body
    data = body["data"]
    assert isinstance(data, dict), body
    moments = [datetime.fromisoformat(str(message["createdAt"])) for message in data["messages"]]
    assert moments, data
    assert all(moment.tzinfo is not None for moment in moments), data["messages"]
    return moments


def assert_label_shows_viewer_clock(label: str, moment: datetime, zone: str) -> None:
    """``label`` holds the clock ``zone`` reads at ``moment``; off UTC it does not hold the clock UTC reads, which a naive reading would show."""
    viewer_clock = moment.astimezone(ZoneInfo(zone)).strftime("%H:%M")
    assert viewer_clock in label, {"label": label, "viewer_clock": viewer_clock, "zone": zone}
    utc_clock = moment.astimezone(UTC).strftime("%H:%M")
    if zone != "UTC":
        assert utc_clock not in label, {"label": label, "utc_clock": utc_clock, "zone": zone}
