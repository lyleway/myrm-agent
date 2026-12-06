"""GET /chats/{chat_id}/export files each tool call under the exported reply that answered the turn it ran in.

The client folds a call into the turn whose position among the exported assistant messages equals the call's
``turnIndex``, so the index counts the exported replies and nothing else: a reply a regeneration discarded is not
exported and takes no number. A call belongs to the first reply sent at or after it started. Both tests write through
the real database and the real event-log file and read through the real route, with the process clock at UTC+8, so a
reply time that is read as the host's local time puts every call eight hours after every reply and into the last turn,
on a UTC host too.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import httpx
import pytest
from httpx import ASGITransport

from app.config.settings import settings
from app.database.models.chat import Chat, Message
from app.platform_utils import get_session_factory
from tests.support.host_clock import pin_host_clock_to_utc_plus_8
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")

_START = datetime(2026, 4, 17, 12, 0, 0, tzinfo=UTC)


class _Row(NamedTuple):
    """One message: its role, the second after ``_START`` it was sent, and whether the export reads it."""

    role: str
    second: int
    active: bool = True
    sibling_group: str | None = None


@pytest.fixture(autouse=True)
def _host_clock_at_utc_plus_8() -> Iterator[None]:
    """Run every test here with the process clock at UTC+8, so a time read as the host's local time is eight hours off."""
    with pin_host_clock_to_utc_plus_8():
        yield


@pytest.fixture
async def async_client() -> httpx.AsyncClient:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


def _at(second: int) -> datetime:
    return _START + timedelta(seconds=second)


async def _seed_chat(chat_id: str, rows: list[_Row]) -> None:
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id, title="Attribution", action_mode="fast", source="web"))
        for number, row in enumerate(rows):
            db.add(
                Message(
                    id=f"{chat_id}-m{number}",
                    chat_id=chat_id,
                    role=row.role,
                    content=f"{row.role} {number}",
                    sent_at=_at(row.second),
                    sent_timezone="UTC",
                    created_at=_at(row.second),
                    is_active=row.active,
                    sibling_group_id=row.sibling_group,
                )
            )
        await db.commit()


def _write_tool_calls(chat_id: str, start_seconds: list[int]) -> None:
    """Event-log lines for one finished call per start time, in the shape the harness writes them."""
    log_dir = Path(settings.database.event_log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    events: list[dict[str, object]] = []
    for number, second in enumerate(start_seconds):
        call = {"tool_name": "web_search", "tool_call_id": f"call-{number}"}
        started = _at(second).timestamp()
        events.append({"ts": started, "type": "tool_start", "data": {**call, "query": f"q{number}"}})
        events.append({"ts": started + 0.5, "type": "tool_end", "data": {**call, "duration_ms": 500}})
    lines = (json.dumps({"seq": seq, "sid": chat_id, **event}) + "\n" for seq, event in enumerate(events))
    (log_dir / f"{chat_id}.jsonl").write_text("".join(lines), encoding="utf-8")


async def _exported_turn_indexes(client: httpx.AsyncClient, chat_id: str) -> list[int]:
    res = await client.get(f"/api/v1/chats/{chat_id}/export")
    assert res.status_code == 200, res.text
    return [detail["turnIndex"] for detail in res.json()["data"]["toolCallDetails"]]


@pytest.mark.asyncio
async def test_each_call_is_filed_under_the_reply_of_its_own_turn(async_client: httpx.AsyncClient) -> None:
    chat_id = f"test-attribution-{uuid.uuid4().hex[:8]}"
    await _seed_chat(chat_id, [_Row("user", 0), _Row("assistant", 5), _Row("user", 10), _Row("assistant", 15)])
    _write_tool_calls(chat_id, [1, 2, 11, 12])

    assert await _exported_turn_indexes(async_client, chat_id) == [0, 0, 1, 1]


@pytest.mark.asyncio
async def test_a_discarded_reply_takes_no_turn_number(async_client: httpx.AsyncClient) -> None:
    chat_id = f"test-attribution-regen-{uuid.uuid4().hex[:8]}"
    group = f"{chat_id}-group"
    await _seed_chat(
        chat_id,
        [
            _Row("user", 0),
            _Row("assistant", 5),
            _Row("user", 10),
            _Row("assistant", 15, active=False, sibling_group=group),
            _Row("assistant", 25, sibling_group=group),
        ],
    )
    _write_tool_calls(chat_id, [1, 11, 16])

    assert await _exported_turn_indexes(async_client, chat_id) == [0, 1, 1]
