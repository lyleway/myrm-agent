"""What a chat hands an external agent that starts its conversation without the earlier messages, and when it may."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from myrm_agent_harness.api.delegation import BriefTurn

from app.services.external_agents.delegation.relay import _text_of, brief_turns, relay_history

_LINEAGE = "app.services.external_agents.delegation.relay.chat_lineage_holds_session"


class TestBriefTurns:
    def test_the_users_messages_and_the_assistants_replies_are_kept_in_order(self) -> None:
        messages = [HumanMessage("what is 2+2?"), AIMessage("4"), HumanMessage("and 3+3?"), AIMessage("6")]

        assert brief_turns(messages) == [
            BriefTurn("user", "what is 2+2?"),
            BriefTurn("assistant", "4"),
            BriefTurn("user", "and 3+3?"),
            BriefTurn("assistant", "6"),
        ]

    def test_tool_calls_and_what_they_returned_are_not_handed_over(self) -> None:
        messages = [
            HumanMessage("list the files"),
            AIMessage(content="", tool_calls=[{"name": "ls", "args": {"path": "/secret"}, "id": "c1", "type": "tool_call"}]),
            ToolMessage(content="TOOL-OUTPUT passwords.txt", tool_call_id="c1", name="ls"),
            AIMessage("Here are the files."),
        ]

        turns = brief_turns(messages)

        assert turns == [BriefTurn("user", "list the files"), BriefTurn("assistant", "Here are the files.")]
        assert "TOOL-OUTPUT" not in "".join(turn.text for turn in turns)

    def test_the_reasoning_of_a_reply_is_not_handed_over(self) -> None:
        reply = AIMessage("The answer is 4.", additional_kwargs={"reasoning_content": "PRIVATE-THOUGHTS"})

        assert brief_turns([reply]) == [BriefTurn("assistant", "The answer is 4.")]

    def test_system_messages_and_the_custom_messages_an_extension_injects_are_left_out(self) -> None:
        injected = HumanMessage("EXTENSION-STATE", additional_kwargs={"is_custom_message": True, "custom_type": "ext"})
        messages = [SystemMessage("be brief"), injected, HumanMessage("hello")]

        assert brief_turns(messages) == [BriefTurn("user", "hello")]

    def test_the_text_blocks_of_a_multimodal_message_are_kept_and_its_images_are_not(self) -> None:
        message = HumanMessage(
            content=[
                {"type": "text", "text": "what is wrong here"},
                {"type": "image_url", "image_url": {"url": "file:///private/shot.png"}},
                "and here",
            ]
        )

        assert brief_turns([message]) == [BriefTurn("user", "what is wrong here\nand here")]

    def test_a_block_that_is_not_text_has_no_words_even_when_it_carries_a_text_key(self) -> None:
        message = AIMessage(
            content=[
                {"type": "reasoning", "text": "PRIVATE-THOUGHTS"},
                {"type": "tool_result", "text": "TOOL-OUTPUT"},
                {"type": "text", "text": "The answer is 4."},
            ]
        )

        assert brief_turns([message]) == [BriefTurn("assistant", "The answer is 4.")]

    @pytest.mark.parametrize("content", [None, 7, {"type": "text", "text": "not in a list"}])
    def test_content_that_is_neither_text_nor_a_list_of_blocks_has_no_words(self, content: object) -> None:
        assert _text_of(content) == ""

    def test_a_message_with_no_words_is_dropped(self) -> None:
        messages = [HumanMessage("   "), AIMessage(""), HumanMessage(content=[{"type": "image_url", "image_url": {"url": "x"}}])]

        assert brief_turns(messages) == []

    def test_rows_that_are_not_messages_are_ignored(self) -> None:
        rows: list[object] = [["human", "raw row"], "text", 7, None, HumanMessage("real")]

        assert brief_turns(rows) == [BriefTurn("user", "real")]

    def test_a_compaction_summary_is_an_assistant_turn_like_any_other(self) -> None:
        summary = AIMessage("[Previous conversation summary]\nThey set up the repo.")

        assert brief_turns([summary]) == [BriefTurn("assistant", "[Previous conversation summary]\nThey set up the repo.")]


class TestRelayHistory:
    def test_without_a_chat_there_is_nothing_to_hand_over(self) -> None:
        assert relay_history([HumanMessage("hi")], chat_id=None, agent_name="claude") is None
        assert relay_history([HumanMessage("hi")], chat_id="", agent_name="claude") is None

    def test_without_messages_there_is_nothing_to_hand_over(self) -> None:
        assert relay_history([], chat_id="chat-1", agent_name="claude") is None

    async def test_an_agent_the_chats_lineage_holds_gets_the_messages(self) -> None:
        messages = [HumanMessage("what is 2+2?"), AIMessage("4")]
        provider = relay_history(messages, chat_id="chat-1", agent_name="claude")
        assert provider is not None

        with patch(_LINEAGE, new=AsyncMock(return_value=True)) as holds:
            turns = await provider()

        assert turns == [BriefTurn("user", "what is 2+2?"), BriefTurn("assistant", "4")]
        holds.assert_awaited_once_with("chat-1", "claude")

    async def test_an_agent_new_to_the_chat_gets_nothing(self, caplog: pytest.LogCaptureFixture) -> None:
        provider = relay_history([HumanMessage("my private notes")], chat_id="chat-1", agent_name="claude")
        assert provider is not None

        with patch(_LINEAGE, new=AsyncMock(return_value=False)), caplog.at_level("INFO"):
            turns = await provider()

        assert turns == []
        assert "history_relay_withheld agent=claude" in caplog.text
        assert "my private notes" not in caplog.text

    async def test_the_users_agreement_hands_an_agent_new_to_the_chat_the_messages_without_asking_the_lineage(
        self,
    ) -> None:
        messages = [HumanMessage("what is 2+2?"), AIMessage("4")]
        provider = relay_history(messages, chat_id="chat-1", agent_name="claude", consented=True)
        assert provider is not None

        with patch(_LINEAGE, new=AsyncMock(return_value=False)) as holds:
            turns = await provider()

        assert turns == [BriefTurn("user", "what is 2+2?"), BriefTurn("assistant", "4")]
        holds.assert_not_awaited()

    def test_an_agreement_does_not_make_a_chat_without_messages_or_without_an_id_carry_anything(self) -> None:
        assert relay_history([], chat_id="chat-1", agent_name="claude", consented=True) is None
        assert relay_history([HumanMessage("hi")], chat_id=None, agent_name="claude", consented=True) is None

    async def test_the_lineage_is_read_only_when_the_provider_is_asked(self) -> None:
        holds = AsyncMock(return_value=True)

        with patch(_LINEAGE, new=holds):
            provider = relay_history([HumanMessage("hi")], chat_id="chat-1", agent_name="claude")
            holds.assert_not_awaited()
            assert provider is not None
            await provider()

        holds.assert_awaited_once()
