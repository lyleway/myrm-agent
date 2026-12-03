"""Unit tests: the live revert E2E ends its model turn once the turn is complete and fails at once when it cannot become complete."""

from __future__ import annotations

from typing import cast

import pytest
from cdp_chat.mcp_ui import McpChatSession

from tests.support import chrome_revert_live_turn as turn
from tests.support.chrome_revert_live_turn import TurnEnd, wait_turn_end

_TOKEN = "REVERT_DONE_TOKEN"
_CHAT = cast("McpChatSession", object())

_STREAMING: dict[str, object] = {"isStreaming": True, "userCount": 1, "sample": "working"}
_STOPPED: dict[str, object] = {"isStreaming": False, "userCount": 1, "sample": "finished"}


def _step(key: str, call_id: str) -> dict[str, str]:
    return {"step_key": key, "tool_call_id": call_id}


def _assistant(reply: str, *steps: dict[str, str]) -> dict[str, object]:
    return {"role": "assistant", "content": reply, "progressSteps": list(steps)}


class _ChatWorld:
    """The chat API and the page as the waiter sees them: the stored messages and the page's successive snapshots."""

    def __init__(self, messages: list[dict[str, object]], snapshots: list[dict[str, object]]) -> None:
        self.messages = messages
        self.snapshots = snapshots
        self.polls = 0

    def fetch_messages(self, chat_id: str, *, api_url: str) -> list[dict[str, object]]:
        return self.messages

    async def page_snapshot(self, chat: McpChatSession, script: str) -> dict[str, object]:
        snapshot = self.snapshots[min(self.polls, len(self.snapshots) - 1)]
        self.polls += 1
        return snapshot


@pytest.fixture
def quick_waiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(turn, "heartbeat_once", lambda: None)
    monkeypatch.setattr(turn, "_POLL_SECONDS", 0.001)
    monkeypatch.setattr(turn, "_FIRST_CALL_SECONDS", 0.05)
    monkeypatch.setattr(turn, "_IDLE_SECONDS", 0.05)


def _wait(
    world: _ChatWorld,
    monkeypatch: pytest.MonkeyPatch,
    *,
    file_tool_calls: int,
    timeout_sec: float = 0.5,
    calls_before: int = 0,
):
    monkeypatch.setattr(turn, "fetch_chat_messages", world.fetch_messages)
    monkeypatch.setattr(turn, "evaluate", world.page_snapshot)
    return wait_turn_end(
        _CHAT,
        "chat",
        api_url="http://unused",
        done_token=_TOKEN,
        file_tool_calls=file_tool_calls,
        trace=lambda stage, detail: None,
        calls_before=calls_before,
        timeout_sec=timeout_sec,
    )


@pytest.mark.usefixtures("quick_waiter")
class TestTurnEnd:
    async def test_a_stored_reply_naming_the_token_after_all_calls_ends_the_turn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reply = _assistant(f"all done {_TOKEN}", _step("file_write_tool", "c1"), _step("file_edit_tool", "c2"))
        world = _ChatWorld([{"role": "user", "content": "go"}, reply], [_STREAMING])

        assert await _wait(world, monkeypatch, file_tool_calls=2) == TurnEnd(2, f"all done {_TOKEN}")

    async def test_a_stopped_stream_after_all_calls_ends_the_turn_when_the_reply_lacks_the_token(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = _ChatWorld(
            [_assistant("ok", _step("file_edit_tool", "c1"), _step("file_edit_tool", "c2"))], [_STREAMING, _STOPPED]
        )

        assert await _wait(world, monkeypatch, file_tool_calls=2) == TurnEnd(2, "finished")

    async def test_steps_kept_under_metadata_with_a_tool_name_count_as_calls(self, monkeypatch: pytest.MonkeyPatch) -> None:
        message: dict[str, object] = {
            "role": "assistant",
            "content": _TOKEN,
            "metadata": {"progressSteps": [{"tool_name": "file_write_tool", "tool_call_id": "m1"}]},
        }

        assert await _wait(_ChatWorld([message], [_STREAMING]), monkeypatch, file_tool_calls=1) == TurnEnd(1, _TOKEN)

    async def test_a_later_turn_ends_once_the_chat_holds_all_calls_and_its_own_reply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _assistant("first turn done", _step("file_write_tool", "c1"))
        second = _assistant(f"second turn done {_TOKEN}", _step("file_edit_tool", "c2"), _step("file_edit_tool", "c3"))
        world = _ChatWorld([{"role": "user", "content": "one"}, first, {"role": "user", "content": "two"}, second], [_STREAMING])

        assert await _wait(world, monkeypatch, file_tool_calls=3, calls_before=1) == TurnEnd(3, f"second turn done {_TOKEN}")


@pytest.mark.usefixtures("quick_waiter")
class TestTurnThatCannotComplete:
    async def test_a_page_that_never_streamed_does_not_end_the_turn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Before the stream starts the page reports "not streaming" as well; that is not the end of the turn.
        world = _ChatWorld([_assistant("ok", _step("file_edit_tool", "c1"))], [_STOPPED])

        with pytest.raises(AssertionError, match="did not end"):
            await _wait(world, monkeypatch, file_tool_calls=1, timeout_sec=0.2)

    async def test_one_call_recorded_twice_is_one_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        world = _ChatWorld([_assistant(_TOKEN, _step("file_edit_tool", "same"), _step("file_edit_tool", "same"))], [_STREAMING])

        with pytest.raises(AssertionError, match="did not end.*calls=1"):
            await _wait(world, monkeypatch, file_tool_calls=2, timeout_sec=0.2)

    async def test_a_model_that_only_names_a_tool_in_its_reply_made_no_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        talker = _assistant("I would use file_write_tool", _step("web_search_tool", "w1"))

        with pytest.raises(AssertionError, match="no file tool call"):
            await _wait(_ChatWorld([talker], [_STREAMING]), monkeypatch, file_tool_calls=1, timeout_sec=5.0)

    async def test_a_later_turn_short_of_the_chat_total_does_not_end_on_its_reply(self, monkeypatch: pytest.MonkeyPatch) -> None:
        first = _assistant("first turn done", _step("file_write_tool", "c1"))
        second = _assistant(f"second turn done {_TOKEN}", _step("file_edit_tool", "c2"))
        world = _ChatWorld([first, second], [_STREAMING, _STOPPED])

        with pytest.raises(AssertionError, match="stopped with 2 of 3"):
            await _wait(world, monkeypatch, file_tool_calls=3, calls_before=1, timeout_sec=5.0)

    async def test_a_later_turn_that_adds_no_call_fails_although_the_chat_holds_the_calls_and_reply_of_the_turn_before(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _assistant(f"first turn done {_TOKEN}", _step("file_write_tool", "c1"))

        with pytest.raises(AssertionError, match="no file tool call"):
            await _wait(_ChatWorld([first], [_STREAMING]), monkeypatch, file_tool_calls=3, calls_before=1, timeout_sec=5.0)

    async def test_a_stream_that_stops_after_one_of_two_calls_fails_once_the_idle_window_passes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = _ChatWorld([_assistant("oops", _step("file_write_tool", "c1"))], [_STREAMING, _STOPPED])

        with pytest.raises(AssertionError, match="stopped with 1 of 2"):
            await _wait(world, monkeypatch, file_tool_calls=2, timeout_sec=5.0)
