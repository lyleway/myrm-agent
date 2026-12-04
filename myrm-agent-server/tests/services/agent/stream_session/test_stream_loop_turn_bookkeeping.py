"""What stream_loop keeps count of while a turn streams and stamps on its ``message_end``: cost, prewarm, lazy session."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.stream_session import stream_loop
from tests.support.stream_loop_session import (
    MESSAGE_ID,
    Event,
    drive,
    drive_raw,
    lane_votes,
    make_session,
    of_type,
    scripted_stream,
)


@pytest.fixture(autouse=True)
def _plain_lane() -> Iterator[None]:
    with lane_votes():
        yield


def _usage(data: object) -> Event:
    return {"type": "token_usage", "data": data}


def _message_end() -> Event:
    return {"type": "message_end"}


async def _message_end_of(session: SimpleNamespace, chunks: Sequence[Event]) -> Event:
    return of_type(await drive(session, scripted_stream(chunks)), "message_end")[0]


@pytest.mark.asyncio
async def test_message_end_carries_the_cost_accumulated_over_the_turn() -> None:
    end = await _message_end_of(make_session(), [_usage({"cost_usd": 0.0025}), _usage({"cost_usd": 0.003}), _message_end()])

    assert end["cost_usd"] == pytest.approx(0.0055)


@pytest.mark.asyncio
async def test_a_cost_already_stamped_on_message_end_is_kept() -> None:
    end = await _message_end_of(make_session(), [_usage({"cost_usd": 0.002}), {"type": "message_end", "cost_usd": 9.0}])

    assert end["cost_usd"] == 9.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "report",
    ["n/a", {"cost_usd": "free", "usage": "n/a"}, {"cost_usd": -1, "usage": {"total_tokens": "many"}}],
    ids=["not-a-mapping", "non-numeric", "negative-cost"],
)
async def test_malformed_usage_reports_add_no_cost(report: object) -> None:
    end = await _message_end_of(make_session(), [_usage(report), _message_end()])

    assert "cost_usd" not in end


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extra_context", "stamped"),
    [
        ({"turn_prewarm_hit": True, "turn_prewarm_ms": 42}, {"turn_prewarm_hit": True, "turn_prewarm_ms": 42}),
        ({"turn_prewarm_hit": False}, {"turn_prewarm_hit": False}),
        ({"turn_prewarm_ms": "slow"}, {}),
        ({}, {}),
    ],
    ids=["hit-with-duration", "miss", "unusable-duration", "no-prewarm"],
)
async def test_message_end_reports_the_prewarm_outcome_only_when_the_turn_recorded_one(
    extra_context: dict[str, object], stamped: dict[str, object]
) -> None:
    end = await _message_end_of(make_session(extra_context=extra_context), [_message_end()])

    assert {key: value for key, value in end.items() if key.startswith("turn_prewarm")} == stamped


@pytest.mark.asyncio
async def test_a_rate_limit_warning_is_attributed_to_the_turn_that_raised_it() -> None:
    warning: Event = {"type": "rate_limit_warning", "messageId": "stale", "data": {"retry_after": 3}}

    events = await drive(make_session(), scripted_stream([warning]))

    assert of_type(events, "rate_limit_warning")[0]["messageId"] == MESSAGE_ID


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "forwarded"), [(None, True), ("full", True), ("off", False)], ids=["unset", "full", "off"])
async def test_reasoning_is_forwarded_unless_the_display_mode_is_off(mode: str | None, forwarded: bool) -> None:
    session = make_session()
    if mode is not None:
        session.params.reasoning_display_mode = mode

    events = await drive(session, scripted_stream([{"type": "reasoning", "data": "thinking it over"}, _message_end()]))

    assert bool(of_type(events, "reasoning")) is forwarded


@pytest.mark.asyncio
async def test_a_chunk_that_cannot_be_serialized_is_forwarded_as_text_and_the_turn_goes_on() -> None:
    real_from_any = stream_loop.SSEEnvelope.from_any

    def _reject_probe(chunk: object) -> object:
        if isinstance(chunk, dict) and chunk.get("type") == "unserializable_probe":
            raise ValueError("cannot serialize")
        return real_from_any(chunk)

    with patch.object(stream_loop.SSEEnvelope, "from_any", side_effect=_reject_probe):
        raw = await drive_raw(make_session(), scripted_stream([{"type": "unserializable_probe"}, _message_end()]))

    assert any(chunk.startswith("data: ") and "unserializable_probe" in chunk for chunk in raw)
    assert any('"message_end"' in chunk for chunk in raw)


@pytest.mark.asyncio
async def test_the_first_visible_reply_commits_the_lazy_session() -> None:
    session = make_session(pending_session_draft=SimpleNamespace(committed=False))

    with patch.object(stream_loop, "commit_lazy_session_barrier", new_callable=AsyncMock) as commit:
        await drive(session, scripted_stream([{"type": "message", "data": "hello"}]))

    commit.assert_awaited_once_with(session)


@pytest.mark.asyncio
async def test_an_already_committed_session_is_not_committed_again() -> None:
    session = make_session(pending_session_draft=SimpleNamespace(committed=True))

    with patch.object(stream_loop, "commit_lazy_session_barrier", new_callable=AsyncMock) as commit:
        await drive(session, scripted_stream([{"type": "message", "data": "hello"}]))

    commit.assert_not_awaited()
