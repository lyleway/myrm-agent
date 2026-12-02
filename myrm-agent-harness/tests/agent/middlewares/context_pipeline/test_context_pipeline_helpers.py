"""Tests for context pipeline helper functions.

Covers request metadata parsing, tool schema canonicalization, cache usage
feedback resolution, and compression intent extraction — keeping the helper
layer fully exercised without middleware orchestration.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, patch

import pytest
from langchain.agents.middleware import ModelRequest
from langchain_core.messages import HumanMessage
from pydantic import BaseModel

from myrm_agent_harness.agent.context_management.infra.schemas import (
    CacheUsageFeedback,
    CompressionIntent,
)
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers import (
    RequestTokens,
    _canonical_json,
    _to_json_safe,
    emit_pruning_events,
    estimate_request_tokens,
    extract_compression_intent,
    extract_tool_names_and_schemas,
    resolve_cache_usage_feedback,
    resolve_context_budget_metadata,
)


def _make_request(*, tools: list[object] | None = None) -> ModelRequest:
    return ModelRequest(messages=[HumanMessage(content="hi")], model=object(), tools=tools)


class _ArgsSchema(BaseModel):
    path: str


class _ToolWithSchema:
    name = "tool_a"
    description = "tool a description"
    args_schema = _ArgsSchema


class _ToolWithCallSchema:
    name = "tool_b"
    description = "tool b description"
    tool_call_schema: ClassVar[dict[str, object]] = {
        "name": "tool_b",
        "parameters": {"type": "object"},
    }


class _ToolFallback:
    name = "tool_c"
    description = "tool c description"
    args: ClassVar[dict[str, object]] = {"x": 1}


class TestExtractCompressionIntent:
    def test_with_intent_dict(self) -> None:
        result = extract_compression_intent(
            {
                "compression_intent": {
                    "focus_files": ["a.py"],
                    "user_goal_hint": "refactor",
                }
            }
        )
        assert result is not None
        assert result["focus_files"] == ["a.py"]
        assert result["user_goal_hint"] == "refactor"

    def test_with_typed_intent(self) -> None:
        intent = CompressionIntent(focus_modules=["m1"])
        result = extract_compression_intent({"compression_intent": intent})
        assert result is not None
        assert result["focus_modules"] == ["m1"]

    def test_without_intent(self) -> None:
        assert extract_compression_intent({}) is None


class TestResolveCacheUsageFeedback:
    def test_explicit_metadata_wins(self) -> None:
        feedback = resolve_cache_usage_feedback(
            {
                "cache_hit_rate": 0.9,
                "cached_tokens": 1000,
                "input_tokens": 2000,
                "cache_feedback_calls": 3,
            }
        )
        assert feedback is not None
        assert feedback.cache_hit_rate == pytest.approx(0.9)
        assert feedback.calls == 3

    def test_falls_back_to_collector(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers as helpers

        fallback = CacheUsageFeedback(calls=5, input_tokens=100, cached_tokens=50, cache_hit_rate=0.5)
        monkeypatch.setattr(helpers, "get_cache_usage_feedback", lambda: fallback)
        assert resolve_cache_usage_feedback({}) is fallback

    def test_none_feedback_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers as helpers

        monkeypatch.setattr(helpers, "get_cache_usage_feedback", lambda: None)
        assert resolve_cache_usage_feedback({}) is None


class TestResolveContextBudgetMetadata:
    def test_with_tools(self) -> None:
        request = _make_request(tools=[_ToolWithSchema()])
        metadata = resolve_context_budget_metadata(request)
        assert "bound_tool_overhead_tokens" in metadata
        assert metadata["bound_tool_overhead_tokens"] > 0

    def test_without_tools(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The tracker lives in a ContextVar, so a last_call left behind by an earlier test in the
        # same context would add a key this case asserts is absent. Reset it at the source.
        from myrm_agent_harness.utils.token_economics import tracker as tracker_module

        monkeypatch.setattr(tracker_module, "get_token_tracker", lambda: None)
        request = _make_request(tools=[])
        assert resolve_context_budget_metadata(request) == {}

    def test_with_tracker_last_call(self, monkeypatch: pytest.MonkeyPatch) -> None:

        from myrm_agent_harness.utils.token_economics.tracker import (
            TokenTracker,
            TokenUsage,
        )

        tracker = TokenTracker()
        tracker.usage.last_call = TokenUsage(prompt_tokens=42000, completion_tokens=0)
        monkeypatch.setattr(
            "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
            lambda: tracker,
        )
        metadata = resolve_context_budget_metadata(_make_request(tools=[]))
        assert metadata["last_provider_prompt_tokens"] == 42000

    def test_tracker_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from myrm_agent_harness.utils.token_economics.tracker import get_token_tracker

        original = get_token_tracker
        monkeypatch.setattr(
            "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
            lambda: None,
        )
        request = _make_request(tools=[_ToolWithSchema()])
        metadata = resolve_context_budget_metadata(request)
        assert "last_provider_prompt_tokens" not in metadata
        assert "bound_tool_overhead_tokens" in metadata
        monkeypatch.setattr(
            "myrm_agent_harness.utils.token_economics.tracker.get_token_tracker",
            original,
        )


class TestExtractToolNamesAndSchemas:
    def test_returns_none_without_tools(self) -> None:
        assert extract_tool_names_and_schemas(_make_request(tools=None)) is None
        assert extract_tool_names_and_schemas(_make_request(tools=[])) is None

    def test_dict_tool(self) -> None:
        request = _make_request(tools=[{"name": "dict_tool", "description": "d", "args": {}}])
        result = extract_tool_names_and_schemas(request)
        assert result is not None
        assert result[0][0] == "dict_tool"
        assert "dict_tool" in result[0][1]

    def test_args_schema_tool(self) -> None:
        request = _make_request(tools=[_ToolWithSchema()])
        result = extract_tool_names_and_schemas(request)
        assert result is not None
        assert result[0][0] == "tool_a"
        assert '"path"' in result[0][1]

    def test_tool_call_schema_tool(self) -> None:
        request = _make_request(tools=[_ToolWithCallSchema()])
        result = extract_tool_names_and_schemas(request)
        assert result is not None
        assert result[0][0] == "tool_b"
        assert "tool_b" in result[0][1]

    def test_fallback_payload_tool(self) -> None:
        request = _make_request(tools=[_ToolFallback()])
        result = extract_tool_names_and_schemas(request)
        assert result is not None
        assert result[0][0] == "tool_c"
        assert "tool c description" in result[0][1]

    def test_unnamed_tool_skipped(self) -> None:
        request = _make_request(tools=[object()])
        assert extract_tool_names_and_schemas(request) is None

    def test_mixed_tools(self) -> None:
        request = _make_request(tools=[{"name": "dict_tool", "args": {}}, object()])
        result = extract_tool_names_and_schemas(request)
        assert result is not None
        assert len(result) == 1
        assert result[0][0] == "dict_tool"


class TestEstimateRequestTokens:
    def test_splits_messages_from_the_bound_tools(self) -> None:
        meta = {"bound_tool_overhead_tokens": 700}
        tokens = estimate_request_tokens([HumanMessage(content="hi")], meta)
        assert tokens.tools == 700
        assert tokens.messages > 0
        assert tokens.provider_prompt == 0
        assert tokens.total == tokens.messages + 700

    def test_total_never_falls_below_what_the_provider_billed(self) -> None:
        meta = {"bound_tool_overhead_tokens": 10, "last_provider_prompt_tokens": 5000}
        assert estimate_request_tokens([HumanMessage(content="hi")], meta).total == 5000

    def test_total_is_the_local_estimate_when_it_is_larger(self) -> None:
        assert RequestTokens(messages=900, tools=300, provider_prompt=1000).total == 1200

    def test_no_metadata_means_no_tools_and_no_anchor(self) -> None:
        tokens = estimate_request_tokens([HumanMessage(content="hi")], {})
        assert (tokens.tools, tokens.provider_prompt) == (0, 0)


class TestEmitPruningEvents:
    @staticmethod
    def _result(**overrides: object) -> SimpleNamespace:
        base: dict[str, object] = {"operations": [], "tokens_saved": 0, "metadata": {}}
        return SimpleNamespace(**{**base, **overrides})

    @pytest.mark.asyncio
    async def test_nothing_is_announced_when_the_pipeline_left_the_context_alone(self) -> None:
        with patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new=AsyncMock()) as dispatch:
            await emit_pruning_events(self._result(), _make_request())  # type: ignore[arg-type]
        dispatch.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_expired_context_pruned_is_announced(self) -> None:
        result = self._result(operations=["cache_ttl_prune"], tokens_saved=120)
        with patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new=AsyncMock()) as dispatch:
            await emit_pruning_events(result, _make_request())  # type: ignore[arg-type]
        dispatch.assert_awaited_once()
        assert dispatch.await_args_list[0].args[1]["message"] == "Expired context pruned"
        assert dispatch.await_args_list[0].args[1]["tokens_saved"] == 120

    @pytest.mark.asyncio
    async def test_compression_is_announced_with_its_snapshot_path(self) -> None:
        result = self._result(
            operations=["compress"], tokens_saved=900, metadata={"context_snapshot_path": "/tmp/snap.jsonl.gz"}
        )
        with patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new=AsyncMock()) as dispatch:
            await emit_pruning_events(result, _make_request())  # type: ignore[arg-type]
        payload = dispatch.await_args_list[0].args[1]
        assert payload["message"] == "Context compressed"
        assert payload["snapshot_path"] == "/tmp/snap.jsonl.gz"

    @pytest.mark.asyncio
    async def test_compression_that_saved_nothing_is_not_announced(self) -> None:
        with patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new=AsyncMock()) as dispatch:
            await emit_pruning_events(self._result(operations=["compress"]), _make_request())  # type: ignore[arg-type]
        dispatch.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failing_dispatch_never_reaches_the_model_call(self) -> None:
        result = self._result(operations=["cache_ttl_prune", "summarize"], tokens_saved=50)
        failing = AsyncMock(side_effect=RuntimeError("stream closed"))
        with patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new=failing):
            await emit_pruning_events(result, _make_request())  # type: ignore[arg-type]
        assert failing.await_count == 2


class TestToJsonSafe:
    def test_primitives_passthrough(self) -> None:
        assert _to_json_safe(None) is None
        assert _to_json_safe("s") == "s"
        assert _to_json_safe(1) == 1
        assert _to_json_safe(1.5) == 1.5
        assert _to_json_safe(True) is True

    def test_mapping_and_sequence(self) -> None:
        assert _to_json_safe({"a": [1, 2]}) == {"a": [1, 2]}
        assert _to_json_safe([1, "x"]) == [1, "x"]

    def test_type_objects(self) -> None:
        assert _to_json_safe(str) == {"type": "str"}
        assert _to_json_safe(object()) == {"type": "object"}


class TestCanonicalJson:
    def test_sorted_keys(self) -> None:
        payload = _canonical_json({"b": 1, "a": 2})
        assert payload == '{"a": 2, "b": 1}'
