"""How stream_loop ends a turn that cannot go on: context exhausted after compaction, a privacy block, an unexpected error."""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.core.security.guards.privacy_ladder import (
    PrivacyFailClosedViolationError,
    PrivacyLadderLevel,
    PrivacyLadderVerdict,
    PrivacyLadderViolationType,
)

from app.services.agent.stream_session.stream_notices import PRIVACY_BLOCKED_HEADER
from app.services.chat.chat_service import ChatService
from tests.support.stream_loop_session import (
    CHAT_ID,
    MESSAGE_ID,
    drive,
    drive_raw,
    lane_votes,
    make_session,
    of_type,
    scripted_stream,
)

_COMPRESSION_EXHAUSTED = (
    "data: " + json.dumps({"type": "error", "compression_exhausted": True, "data": "context too long"}) + "\n\n"
)
_TARGET = "/etc/passwd"
_REASON = "path leaves the workspace"


@pytest.fixture(autouse=True)
def _plain_lane() -> Iterator[None]:
    with lane_votes():
        yield


@pytest.mark.asyncio
async def test_compression_exhaustion_drops_the_last_turn_and_resets_the_context_before_the_error() -> None:
    undo = AsyncMock(return_value=SimpleNamespace(success=True, deleted_count=2))

    with (
        patch.object(ChatService, "undo_last_turn", undo),
        patch("app.platform_utils.get_session_factory", return_value=MagicMock()),
    ):
        events = await drive(make_session(), scripted_stream([_COMPRESSION_EXHAUSTED]))

    undo.assert_awaited_once_with(CHAT_ID)
    reset = of_type(events, "context_overflow_reset")[0]
    assert reset["terminal_code"] == "context_overflow_after_compaction"
    assert reset["data"] == {"chat_id": CHAT_ID}
    # The client still receives the error itself, after the reset that tells it to start a fresh context.
    assert [event["type"] for event in events if event["type"] in {"context_overflow_reset", "error"}] == [
        "context_overflow_reset",
        "error",
    ]


@pytest.mark.asyncio
async def test_a_failing_undo_still_resets_the_context() -> None:
    undo = AsyncMock(side_effect=RuntimeError("db down"))

    with (
        patch.object(ChatService, "undo_last_turn", undo),
        patch("app.platform_utils.get_session_factory", return_value=MagicMock()),
    ):
        events = await drive(make_session(), scripted_stream([_COMPRESSION_EXHAUSTED]))

    undo.assert_awaited_once_with(CHAT_ID)
    assert len(of_type(events, "context_overflow_reset")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("session_kwargs", [{"resume_value": "approved"}, {"chat_id": None}], ids=["resumed-turn", "no-chat"])
async def test_compression_exhaustion_is_left_alone_without_a_chat_or_on_a_resumed_turn(
    session_kwargs: dict[str, object],
) -> None:
    undo = AsyncMock()

    with patch.object(ChatService, "undo_last_turn", undo):
        events = await drive(make_session(**session_kwargs), scripted_stream([_COMPRESSION_EXHAUSTED]))

    undo.assert_not_awaited()
    assert of_type(events, "context_overflow_reset") == []
    assert len(of_type(events, "error")) == 1


def _privacy_error(verdict: PrivacyLadderVerdict) -> PrivacyFailClosedViolationError:
    return PrivacyFailClosedViolationError(verdict, _TARGET)


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en", "zh-CN"])
async def test_a_privacy_block_ends_the_turn_with_a_structured_event_and_a_localized_message(locale: str) -> None:
    verdict = PrivacyLadderVerdict(
        is_allowed=False,
        level=PrivacyLadderLevel.WORKSPACE,
        violation_type=PrivacyLadderViolationType.WORKSPACE_BOUNDARY_ESCAPED,
        reason=_REASON,
    )

    events = await drive(
        make_session(locale=locale), scripted_stream([{"type": "message", "data": "writing"}], then_raise=_privacy_error(verdict))
    )

    blocked = of_type(events, "privacy_ladder_blocked")[0]
    assert blocked["messageId"] == MESSAGE_ID
    assert blocked["level"] == PrivacyLadderLevel.WORKSPACE.value
    assert blocked["violation_type"] == PrivacyLadderViolationType.WORKSPACE_BOUNDARY_ESCAPED.value
    assert blocked["reason"] == _REASON
    assert blocked["target_path"] == _TARGET
    explanation = of_type(events, "message")[-1]["data"]
    assert isinstance(explanation, str)
    assert PRIVACY_BLOCKED_HEADER["zh" if locale == "zh-CN" else "en"] in explanation
    assert _REASON in explanation
    assert _TARGET in explanation
    assert events[-1]["type"] == "message_end"
    assert events[-1]["completion_status"] == "privacy_ladder_blocked"


@pytest.mark.asyncio
async def test_a_privacy_verdict_without_level_or_type_is_reported_as_unknown() -> None:
    events = await drive(make_session(), scripted_stream([], then_raise=_privacy_error(PrivacyLadderVerdict(is_allowed=False))))

    blocked = of_type(events, "privacy_ladder_blocked")[0]
    assert blocked["level"] == "unknown"
    assert blocked["violation_type"] == "unknown"


@pytest.mark.asyncio
async def test_an_unexpected_error_reaches_the_caller_after_the_chunks_already_sent() -> None:
    received: list[str] = []
    stream = scripted_stream([{"type": "message", "data": "partial"}], then_raise=RuntimeError("model exploded"))

    with pytest.raises(RuntimeError, match="model exploded"):
        await drive_raw(make_session(), stream, received=received)

    assert any('"partial"' in chunk for chunk in received)
