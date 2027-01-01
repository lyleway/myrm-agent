"""Tests for the ACP callback handler's session updates, the messages around tool calls and its helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Self

import pytest
from acp.schema import (
    AgentMessageChunk,
    AgentThoughtChunk,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
)

from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler, StartupPrelude
from myrm_agent_harness.toolkits.acp.types import (
    RuntimeEventType,
)
from tests.toolkits.acp.runtime.acp._callback_support import _handler, _queued


def _texts(handler: AcpCallbackHandler) -> list[str]:
    return [str(event.data["content"]) for event in _queued(handler) if event.type is RuntimeEventType.TEXT_DELTA]


def _said(text: str) -> AgentMessageChunk:
    return AgentMessageChunk(content=TextContentBlock(text=text))


def _called(call_id: str = "t1", title: str = "bash") -> ToolCallStart:
    return ToolCallStart(tool_call_id=call_id, title=title, kind="execute")


class TestAcpCallbackHandlerSessionUpdate:
    async def test_an_agent_message_is_text_of_the_turn_the_host_named(self) -> None:
        handler = _handler()

        await handler.session_update("agent-session", _said("hello world"))

        (event,) = _queued(handler)
        assert (event.type, event.data["content"], event.session_id) == (
            RuntimeEventType.TEXT_DELTA,
            "hello world",
            "s1",
        )

    async def test_a_tool_call_starts_and_finishes_as_tool_events(self) -> None:
        handler = _handler()

        await handler.session_update("agent-session", _called("tc1"))
        await handler.session_update("agent-session", ToolCallProgress(tool_call_id="tc1", status="completed"))

        start, result = _queued(handler)
        assert (start.type, start.data["tool_name"], start.data["tool_call_id"]) == (
            RuntimeEventType.TOOL_START,
            "bash",
            "tc1",
        )
        assert (result.type, result.data["tool_call_id"], result.data["is_error"]) == (
            RuntimeEventType.TOOL_RESULT,
            "tc1",
            False,
        )

    async def test_a_failed_tool_call_is_a_failed_result(self) -> None:
        handler = _handler()

        await handler.session_update("agent-session", ToolCallProgress(tool_call_id="tc1", status="failed"))

        (result,) = _queued(handler)
        assert result.data["is_error"] is True

    async def test_a_shell_call_whose_output_is_in_its_metadata_gives_that_output(self) -> None:
        """A shell that runs in a terminal keeps its output in the metadata, and its content holds only the terminal."""
        handler = _handler()
        await handler.session_update("agent-session", _called("tc1"))
        update = ToolCallProgress.model_validate(
            {
                "toolCallId": "tc1",
                "status": "completed",
                "content": [{"type": "terminal", "terminalId": "t1"}],
                "_meta": {"terminal_output": "hello\n", "terminal_exit": {"exitCode": 0}},
            }
        )

        await handler.session_update("agent-session", update)

        _, result = _queued(handler)
        assert result.data["output"] == "hello\n"

    async def test_a_call_whose_content_is_text_gives_that_text_not_its_metadata(self) -> None:
        handler = _handler()
        await handler.session_update("agent-session", _called("tc1", title="read"))
        update = ToolCallProgress.model_validate(
            {
                "toolCallId": "tc1",
                "status": "completed",
                "content": [{"type": "content", "content": {"type": "text", "text": "alpha beta\n"}}],
                "_meta": {"terminal_output": "not this"},
            }
        )

        await handler.session_update("agent-session", update)

        _, result = _queued(handler)
        assert result.data["output"] == "alpha beta\n"

    async def test_a_thought_is_reasoning(self) -> None:
        handler = _handler()

        await handler.session_update("agent-session", AgentThoughtChunk(content=TextContentBlock(text="thinking...")))

        (event,) = _queued(handler)
        assert (event.type, event.data["content"]) == (RuntimeEventType.REASONING_DELTA, "thinking...")

    async def test_a_new_turn_drops_what_an_earlier_one_left_queued(self) -> None:
        handler = _handler()
        await handler.session_update("agent-session", _said("left over"))

        handler.begin_turn(None, "s2")

        assert _queued(handler) == []

    async def test_what_the_agent_sent_before_the_turn_began_is_not_its_output(self) -> None:
        """The history a loaded session replays arrives before the turn, and is dropped when the turn begins."""
        handler = _handler()
        await handler.session_update("agent-session", _said("replayed history"))

        handler.begin_turn(None, "chat-1")
        await handler.session_update("agent-session", _said("new"))

        assert _texts(handler) == ["new"]


class TestMessagesAroundAToolCall:
    async def test_the_text_after_a_tool_call_is_set_apart_from_the_text_before_it(self) -> None:
        handler = _handler()

        await handler.session_update("a", _said("Let me look."))
        await handler.session_update("a", _called())
        await handler.session_update("a", _said("Found it."))

        assert _texts(handler) == ["Let me look.", "\n\nFound it."]

    async def test_chunks_of_one_message_are_not_broken_up(self) -> None:
        handler = _handler()

        await handler.session_update("a", _said("Let me "))
        await handler.session_update("a", _said("look."))

        assert _texts(handler) == ["Let me ", "look."]

    async def test_the_newlines_the_agent_wrote_count_towards_the_break(self) -> None:
        handler = _handler()

        await handler.session_update("a", _said("one\n"))
        await handler.session_update("a", _called("t1"))
        await handler.session_update("a", _said("two"))
        await handler.session_update("a", _called("t2"))
        await handler.session_update("a", _said("\n\nthree"))

        assert _texts(handler) == ["one\n", "\ntwo", "\n\nthree"]

    async def test_several_tool_calls_in_a_row_make_one_break(self) -> None:
        handler = _handler()

        await handler.session_update("a", _said("before"))
        await handler.session_update("a", _called("t1"))
        await handler.session_update("a", _called("t2"))
        await handler.session_update("a", _said("after"))

        assert _texts(handler) == ["before", "\n\nafter"]

    async def test_text_with_nothing_before_it_is_left_alone(self) -> None:
        handler = _handler()

        await handler.session_update("a", _called())
        await handler.session_update("a", _said("first words"))

        assert _texts(handler) == ["first words"]

    async def test_a_new_turn_does_not_continue_the_text_of_the_one_before(self) -> None:
        handler = _handler()
        await handler.session_update("a", _said("earlier turn"))
        handler.begin_turn(None, "s2")

        await handler.session_update("a", _called())
        await handler.session_update("a", _said("fresh start"))

        assert _texts(handler) == ["fresh start"]


_BANNER = "pi 1.12.0 - startup notes"


class TestTheStartupTextOfANewSession:
    async def test_the_startup_text_the_adapter_sent_is_not_the_turn_output(self) -> None:
        handler = _handler()
        handler.begin_turn(None, "chat-1", startup=StartupPrelude("agent-session", _BANNER))

        await handler.session_update("agent-session", _said(_BANNER))
        await handler.session_update("agent-session", _said("reply"))

        assert _texts(handler) == ["reply"]

    async def test_a_startup_text_that_came_before_the_turn_is_dropped_with_the_rest_of_the_history(self) -> None:
        handler = _handler()
        await handler.session_update("agent-session", _said(_BANNER))

        handler.begin_turn(None, "chat-1", startup=StartupPrelude("agent-session", _BANNER))
        await handler.session_update("agent-session", _said("reply"))

        assert _texts(handler) == ["reply"]

    async def test_a_reply_that_repeats_the_startup_text_later_is_kept(self) -> None:
        handler = _handler()
        handler.begin_turn(None, "chat-1", startup=StartupPrelude("agent-session", _BANNER))

        await handler.session_update("agent-session", _said("hello"))
        await handler.session_update("agent-session", _said(_BANNER))

        assert _texts(handler) == ["hello", _BANNER]

    async def test_a_first_message_that_is_not_exactly_the_startup_text_is_kept(self) -> None:
        handler = _handler()
        handler.begin_turn(None, "chat-1", startup=StartupPrelude("agent-session", _BANNER))

        await handler.session_update("agent-session", _said(_BANNER + " "))

        assert _texts(handler) == [_BANNER + " "]

    async def test_the_first_message_of_another_session_does_not_use_up_the_startup_text(self) -> None:
        handler = _handler()
        handler.begin_turn(None, "chat-1", startup=StartupPrelude("agent-session", _BANNER))

        await handler.session_update("other-session", _said(_BANNER))
        await handler.session_update("agent-session", _said(_BANNER))

        assert _texts(handler) == [_BANNER]

    async def test_a_turn_with_no_startup_text_keeps_every_message(self) -> None:
        handler = _handler()

        await handler.session_update("agent-session", _said(_BANNER))

        assert _texts(handler) == [_BANNER]


class TestAcpCallbackHelpers:
    """Pure helper boundaries: text extraction and safe-path resolution."""

    def test_extract_text_content_none(self) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        assert mod._extract_text_content(None) is None

    def test_extract_text_content_non_text_type(self) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        class _Other:
            type = "image"

        assert mod._extract_text_content(_Other()) is None

    def test_extract_text_content_text_no_text_field(self) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        class _Text:
            type = "text"

        assert mod._extract_text_content(_Text()) is None

    def test_resolve_safe_path_inside_cwd(self, tmp_path: Path) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        resolved = mod._resolve_safe_path("sub/file.txt", str(tmp_path))
        assert resolved is not None
        assert str(resolved).startswith(str(tmp_path))

    def test_resolve_safe_path_escape_returns_none(self, tmp_path: Path) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        assert mod._resolve_safe_path("../evil.txt", str(tmp_path)) is None
        assert mod._resolve_safe_path("/etc/passwd", str(tmp_path)) is None

    def test_resolve_safe_path_accepts_what_is_inside_any_extra_folder(self, tmp_path: Path) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        first, second = tmp_path / "first", tmp_path / "second"
        workspace = tmp_path / "ws"

        resolved = [
            mod._resolve_safe_path(str(folder / "f.txt"), str(workspace), [str(first), str(second)])
            for folder in (first, second, tmp_path / "third")
        ]

        assert resolved == [first.resolve() / "f.txt", second.resolve() / "f.txt", None]

    def test_resolve_safe_path_oserror_returns_none(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from myrm_agent_harness.toolkits.acp.runtime.acp import callback as mod

        class _BoomPath(Path):
            def resolve(self, strict: bool = False) -> Self:
                raise OSError("too many symlinks")

        with monkeypatch.context() as m:
            # Force Path(...) inside _resolve_safe_path to hit OSError via resolve.
            m.setattr("myrm_agent_harness.toolkits.acp.runtime.acp.callback.Path", _BoomPath)
            assert mod._resolve_safe_path("file.txt", str(tmp_path)) is None
