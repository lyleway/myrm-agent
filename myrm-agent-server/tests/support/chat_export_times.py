"""What a real-model E2E turn can vouch for in its own chat export: when its messages happened and which reply its tool calls belong to.

[INPUT]
- tests.support.chrome_mcp_e2e::http_json (POS: loopback JSON helper behind the E2E effect guard)

[OUTPUT]
- assert_export_times_and_turns(): reads ``/api/v1/chats/{chat_id}/export`` and checks every message time and tool-call turn

[POS]
Export checks for live Chrome E2E turns. A seeded chat can pin its times, a live turn cannot, so the check is against the clock:
a message stamped at the turn's real time is the same instant whatever zone the host runs in, and a host that stored local time as
if it were UTC is off by its offset.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.support.chrome_mcp_e2e import http_json

# The test process and the server read the same clock; the slack covers the time a stamp and the read of it are apart.
_CLOCK_SLACK = timedelta(minutes=1)


def assert_export_times_and_turns(api_url: str, chat_id: str, *, not_before: datetime) -> None:
    """Every exported message names a UTC offset and falls between ``not_before`` and now; every tool call sits under an exported reply."""
    body = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/export")
    assert isinstance(body, dict), body
    data = body["data"]
    assert isinstance(data, dict), body
    messages = data["messages"]
    assert isinstance(messages, list) and messages, data

    now = datetime.now(UTC)
    for message in messages:
        created = datetime.fromisoformat(str(message["createdAt"]))
        assert created.tzinfo is not None, f"the export stamps a message without a UTC offset: {message['createdAt']}"
        assert not_before - _CLOCK_SLACK <= created <= now + _CLOCK_SLACK, {
            "created_at": message["createdAt"],
            "turn_started": not_before.isoformat(),
            "read_at": now.isoformat(),
        }

    replies = sum(1 for message in messages if message["role"] == "assistant")
    for call in data.get("toolCallDetails") or []:
        assert 0 <= call["turnIndex"] < replies, {"call": call, "exported_replies": replies}
