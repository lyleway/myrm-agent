"""Unit tests: the live revert E2E ends its model turn once the turn is complete (a page that is gone does not matter when the stored
rows already say so), fails at once when it cannot become complete and answers the approval cards of a turn that asks before it
changes a file."""

from __future__ import annotations

from collections.abc import Coroutine
from typing import cast

import pytest
from cdp_chat.mcp_ui import McpChatSession

from tests.support import chrome_revert_live_turn as turn
from tests.support.chrome_revert_live_page import APPROVE_PARKED_JS
from tests.support.chrome_revert_live_turn import TurnEnd, wait_turn_end

_TOKEN = "REVERT_DONE_TOKEN"
_CHAT = cast("McpChatSession", object())

_STREAMING: dict[str, object] = {"isStreaming": True, "userCount": 1, "sample": "working"}
_STOPPED: dict[str, object] = {"isStreaming": False, "userCount": 1, "sample": "finished"}

# What the page answers when asked to press Approve: a card pressed, a card whose buttons are disabled while the run it resumed
# goes on, and no card.
_PRESSED: dict[str, object] = {"approved": True, "queueLen": 1, "label": "Approve"}
_RESUMING: dict[str, object] = {"approved": False, "queueLen": 1}
_NO_CARD: dict[str, object] = {"approved": False, "queueLen": 0}


def _step(key: str, call_id: str) -> dict[str, str]:
    return {"step_key": key, "tool_call_id": call_id}


def _assistant(reply: str, *steps: dict[str, str]) -> dict[str, object]:
    return {"role": "assistant", "content": reply, "progressSteps": list(steps)}


class _ChatWorld:
    """The chat API and the page as the waiter sees them: the stored messages, the page's successive snapshots and its approval cards.

    A page that is ``page_down`` fails every script, as one that was reset or closed after the send does.
    """

    def __init__(
        self,
        messages: list[dict[str, object]],
        snapshots: list[dict[str, object]],
        cards: list[dict[str, object]] | None = None,
        *,
        page_down: bool = False,
    ) -> None:
        self.messages = messages
        self.snapshots = snapshots
        self.cards = cards or [_NO_CARD]
        self.page_down = page_down
        self.polls = 0
        self.card_polls = 0
        self.traces: list[tuple[str, str]] = []

    def trace(self, stage: str, detail: str) -> None:
        self.traces.append((stage, detail))

    def fetch_messages(self, chat_id: str, *, api_url: str) -> list[dict[str, object]]:
        return self.messages

    async def page_snapshot(self, chat: McpChatSession, script: str) -> dict[str, object]:
        if self.page_down:
            raise RuntimeError("Target closed")
        if script == APPROVE_PARKED_JS:
            card = self.cards[min(self.card_polls, len(self.cards) - 1)]
            self.card_polls += 1
            return card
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
    timeout_sec: float | None = 0.5,
    approve_parked: bool = False,
) -> Coroutine[None, None, TurnEnd]:
    monkeypatch.setattr(turn, "fetch_chat_messages", world.fetch_messages)
    monkeypatch.setattr(turn, "evaluate", world.page_snapshot)
    return wait_turn_end(
        _CHAT,
        "chat",
        api_url="http://unused",
        done_token=_TOKEN,
        file_tool_calls=file_tool_calls,
        trace=world.trace,
        approve_parked=approve_parked,
        timeout_sec=timeout_sec,
    )


@pytest.mark.usefixtures("quick_waiter")
class TestTurnEnd:
    async def test_a_stored_reply_naming_the_token_after_all_calls_ends_the_turn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reply = _assistant(f"all done {_TOKEN}", _step("file_write_tool", "c1"), _step("file_edit_tool", "c2"))
        world = _ChatWorld([{"role": "user", "content": "go"}, reply], [_STREAMING])

        assert await _wait(world, monkeypatch, file_tool_calls=2) == TurnEnd(2, f"all done {_TOKEN}")

    async def test_a_page_that_is_gone_does_not_fail_a_turn_whose_stored_rows_are_complete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reply = _assistant(f"all done {_TOKEN}", _step("file_write_tool", "c1"), _step("file_edit_tool", "c2"))
        world = _ChatWorld([reply], [_STREAMING], page_down=True)

        assert await _wait(world, monkeypatch, file_tool_calls=2) == TurnEnd(2, f"all done {_TOKEN}")
        assert world.polls == 0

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

    async def test_a_stream_that_stops_after_one_of_two_calls_fails_once_the_idle_window_passes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = _ChatWorld([_assistant("oops", _step("file_write_tool", "c1"))], [_STREAMING, _STOPPED])

        with pytest.raises(AssertionError, match="stopped with 1 of 2"):
            await _wait(world, monkeypatch, file_tool_calls=2, timeout_sec=5.0)


def _stages(world: _ChatWorld) -> list[str]:
    return [stage for stage, _ in world.traces]


@pytest.mark.usefixtures("quick_waiter")
class TestTurnBehindApprovalCards:
    async def test_the_turn_is_over_only_once_the_cards_are_answered_and_gone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Both calls are stored and the reply names the token while the second card is still on screen: its run has not ended.
        reply = _assistant(f"done {_TOKEN}", _step("file_edit_tool", "c1"), _step("file_write_tool", "c2"))
        world = _ChatWorld([reply], [_STREAMING], cards=[_PRESSED, _RESUMING, _PRESSED, _NO_CARD])

        assert await _wait(world, monkeypatch, file_tool_calls=2, approve_parked=True) == TurnEnd(
            2, f"done {_TOKEN}", approvals=2
        )
        assert world.card_polls == 4
        assert _stages(world).count("approved") == 2

    async def test_a_stopped_stream_does_not_end_the_turn_while_a_card_is_on_screen(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reply = _assistant("ok", _step("file_edit_tool", "c1"), _step("file_edit_tool", "c2"))
        world = _ChatWorld([reply], [_STREAMING, _STOPPED], cards=[_RESUMING, _RESUMING, _NO_CARD])

        assert await _wait(world, monkeypatch, file_tool_calls=2, approve_parked=True) == TurnEnd(2, "finished")
        assert world.card_polls == 3

    async def test_a_model_parked_behind_a_card_has_made_its_first_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # No call is stored while the first one waits for its answer, for longer than the first-call window.
        world = _ChatWorld([{"role": "user", "content": "go"}], [_STREAMING], cards=[_RESUMING])

        with pytest.raises(AssertionError, match="did not end"):
            await _wait(world, monkeypatch, file_tool_calls=1, timeout_sec=0.2, approve_parked=True)

    async def test_a_stream_that_stopped_behind_a_card_is_not_idle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        world = _ChatWorld([_assistant("parked", _step("file_edit_tool", "c1"))], [_STREAMING, _STOPPED], cards=[_RESUMING])

        with pytest.raises(AssertionError, match="did not end"):
            await _wait(world, monkeypatch, file_tool_calls=2, timeout_sec=0.2, approve_parked=True)

    async def test_a_stream_that_stopped_after_the_cards_are_gone_is_idle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        world = _ChatWorld(
            [_assistant("oops", _step("file_edit_tool", "c1"))], [_STREAMING, _STOPPED], cards=[_PRESSED, _NO_CARD]
        )

        with pytest.raises(AssertionError, match="stopped with 1 of 2"):
            await _wait(world, monkeypatch, file_tool_calls=2, timeout_sec=5.0, approve_parked=True)

    async def test_no_card_is_looked_at_unless_the_turn_asks_for_approval(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reply = _assistant(f"all done {_TOKEN}", _step("file_write_tool", "c1"), _step("file_edit_tool", "c2"))
        world = _ChatWorld([reply], [_STREAMING], cards=[_PRESSED])

        assert await _wait(world, monkeypatch, file_tool_calls=2) == TurnEnd(2, f"all done {_TOKEN}")
        assert world.card_polls == 0

    @pytest.mark.parametrize(("approve_parked", "budget"), [(False, "180.0s"), (True, "300.0s")])
    async def test_a_turn_that_asks_first_gets_the_longer_budget(
        self, monkeypatch: pytest.MonkeyPatch, approve_parked: bool, budget: str
    ) -> None:
        reply = _assistant(f"done {_TOKEN}", _step("file_edit_tool", "c1"))
        world = _ChatWorld([reply], [_STREAMING])

        await _wait(world, monkeypatch, file_tool_calls=1, timeout_sec=None, approve_parked=approve_parked)

        assert ("wait_turn_start", f"timeout={budget}") in world.traces
