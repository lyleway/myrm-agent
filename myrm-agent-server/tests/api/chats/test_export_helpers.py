"""Export helpers: the tool-call argument summary, the turn a call belongs to and the agent identity block."""

from __future__ import annotations

import pytest

from app.api.chats.chat.export_helpers import assistant_turn_index_at, build_agent_info, build_args_summary
from app.platform_utils import get_session_factory

_WINDOWS = [(10.0, 1), (20.0, 3)]


class TestBuildArgsSummary:
    def test_flat_input_is_listed_as_key_value_pairs(self) -> None:
        assert build_args_summary({"query": "weather", "limit": 3}) == "query=weather, limit=3"

    @pytest.mark.parametrize("wrapper", ["arguments", "args", "input"])
    def test_a_wrapped_payload_is_summarised_by_its_arguments(self, wrapper: str) -> None:
        assert build_args_summary({wrapper: {"query": "weather"}, "id": "call-1"}) == "query=weather"

    def test_empty_input_has_no_summary(self) -> None:
        assert build_args_summary({}) == ""

    def test_string_arguments_are_kept_as_they_are(self) -> None:
        assert build_args_summary({"arguments": "ls -la"}) == "ls -la"

    def test_a_long_value_is_cut_to_eighty_characters(self) -> None:
        assert build_args_summary({"text": "x" * 100}) == "text=" + "x" * 77 + "..."

    def test_the_whole_summary_is_cut_to_two_hundred_characters(self) -> None:
        summary = build_args_summary({f"key{index}": "v" * 60 for index in range(6)})

        assert len(summary) == 200
        assert summary.endswith("...")


class TestAssistantTurnIndexAt:
    def test_a_call_belongs_to_the_first_reply_sent_at_or_after_it(self) -> None:
        assert assistant_turn_index_at(10.0, _WINDOWS) == 1
        assert assistant_turn_index_at(10.5, _WINDOWS) == 3

    def test_a_call_after_every_reply_belongs_to_the_last_one(self) -> None:
        assert assistant_turn_index_at(99.0, _WINDOWS) == 3

    def test_without_any_reply_the_first_turn_is_assumed(self) -> None:
        assert assistant_turn_index_at(5.0, []) == 0


@pytest.mark.asyncio
async def test_a_missing_or_unknown_agent_has_no_identity_block() -> None:
    async with get_session_factory()() as db:
        assert await build_agent_info(None, db) is None
        assert await build_agent_info("no-such-agent", db) is None
