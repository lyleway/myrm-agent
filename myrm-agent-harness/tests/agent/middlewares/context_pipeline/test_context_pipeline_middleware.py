"""Tests for context pipeline middleware — branch coverage for the rare paths.

Covers factory creation (notes manager wiring), custom vs dynamic pipeline
selection, awrap_model_call branches (notes load, resume overflow, eco mode,
cache TTL prune event, compression event, summary persist, cache-break
detector recording), and the standalone helpers (_count_tool_calls,
_extract_last_message_db_id, _safe_persist_summary).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from myrm_agent_harness.agent.context_management.pipeline import (
    ContextPipeline,
    ProcessorContext,
)
from myrm_agent_harness.agent.context_management.pipeline.base import BaseProcessor
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers import (
    count_tool_calls,
    extract_last_message_db_id,
    safe_persist_summary,
)
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware import (
    create_context_pipeline_middleware,
)

# The helpers moved into ``context_pipeline_helpers``; keep the historical private
# names in this module's test scope so the cases below keep documenting the contract.
_count_tool_calls = count_tool_calls
_extract_last_message_db_id = extract_last_message_db_id
_safe_persist_summary = safe_persist_summary


class _NoOpProcessor(BaseProcessor):
    name = "noop"

    async def should_process(self, context: ProcessorContext) -> bool:
        return False

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        return context


def _mock_llm() -> MagicMock:
    llm = MagicMock()
    llm.model = "test-model"
    llm.api_base = ""
    return llm


def _request(llm: MagicMock, *, context: dict[str, object] | None = None) -> ModelRequest:
    from langgraph.runtime import Runtime

    return ModelRequest(
        model=llm,
        messages=[HumanMessage(content="hi")],
        runtime=Runtime(context=context or {"chat_id": "chat-1", "max_context_tokens": 128000}),
    )


def _result(messages: list | None = None, **overrides) -> ProcessorContext:
    ctx = ProcessorContext(
        messages=messages or [HumanMessage(content="hi")],
        user_query="",
        user_id="u1",
        chat_id="chat-1",
        llm=_mock_llm(),
    )
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


class TestFactory:
    def test_notes_manager_wired_when_llm_provided(self) -> None:
        middleware = create_context_pipeline_middleware(
            llm=_mock_llm(),
            session_notes_llm=_mock_llm(),
        )
        assert getattr(middleware, "session_notes_manager", None) is not None

    def test_notes_manager_none_without_llm(self) -> None:
        middleware = create_context_pipeline_middleware(llm=_mock_llm())
        assert getattr(middleware, "session_notes_manager", None) is None

    def test_graph_node_name_is_fixed(self) -> None:
        assert create_context_pipeline_middleware(llm=_mock_llm()).name == "context_pipeline_middleware"

    def test_get_tools_returns_file_read_tool(self) -> None:
        middleware = create_context_pipeline_middleware(llm=_mock_llm())
        with patch(
            "myrm_agent_harness.agent.meta_tools.create_file_read_tool",
            return_value="file_read_tool",
        ) as mock_create:
            tools = middleware.get_tools()  # type: ignore[attr-defined]
        mock_create.assert_called_once()
        assert tools == ["file_read_tool"]

    def test_custom_pipeline_used_as_is(self) -> None:
        pipeline = ContextPipeline([_NoOpProcessor()])
        middleware = create_context_pipeline_middleware(llm=_mock_llm(), pipeline=pipeline)
        assert middleware is not None


class TestAwrapModelCall:
    @pytest.mark.asyncio
    async def test_basic_passthrough(self) -> None:
        pipeline = ContextPipeline([_NoOpProcessor()])
        middleware = create_context_pipeline_middleware(llm=_mock_llm(), pipeline=pipeline)
        llm = _mock_llm()
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        response = await middleware.awrap_model_call(request, handler)
        handler.assert_awaited_once_with(request)
        assert response is handler.return_value

    @pytest.mark.asyncio
    async def test_dynamic_pipeline_creation(self) -> None:
        llm = _mock_llm()
        fake_pipeline = MagicMock()
        fake_pipeline.process = AsyncMock(return_value=_result())
        fake_pipeline_cls = MagicMock(return_value=fake_pipeline)
        with (
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.build_default_processors",
                return_value=[],
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.ContextPipeline",
                fake_pipeline_cls,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.resolve_cache_ttl_prune_policy",
                return_value=SimpleNamespace(model_family="default", config=None),
            ),
        ):
            middleware = create_context_pipeline_middleware(llm=llm)
            request = _request(llm)
            handler = AsyncMock(return_value=ModelResponse(result=[]))
            await middleware.awrap_model_call(request, handler)
        fake_pipeline.process.assert_awaited_once()
        handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_pipeline_cache_key_includes_compress_start_ratio(self) -> None:
        """Distinct compress_start_ratio values must get distinct cached pipelines."""
        llm = _mock_llm()
        created: list[tuple[int, float | None]] = []

        def _fake_build_processors(**kwargs: object) -> list[BaseProcessor]:
            created.append((int(kwargs["max_context_tokens"]), kwargs.get("compress_start_ratio")))  # type: ignore[arg-type]
            return [_NoOpProcessor()]

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.build_default_processors",
                side_effect=_fake_build_processors,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.resolve_cache_ttl_prune_policy",
                return_value=SimpleNamespace(model_family="default", config=None),
            ),
        ):
            middleware = create_context_pipeline_middleware(llm=llm)
            handler = AsyncMock(return_value=ModelResponse(result=[]))

            await middleware.awrap_model_call(
                _request(llm, context={"chat_id": "c1", "max_context_tokens": 128_000, "compress_start_ratio": 0.35}),
                handler,
            )
            await middleware.awrap_model_call(
                _request(llm, context={"chat_id": "c1", "max_context_tokens": 128_000, "compress_start_ratio": 0.70}),
                handler,
            )
            # Repeating an existing ratio must hit cache rather than rebuilding
            await middleware.awrap_model_call(
                _request(llm, context={"chat_id": "c1", "max_context_tokens": 128_000, "compress_start_ratio": 0.35}),
                handler,
            )

        assert created == [(128_000, 0.35), (128_000, 0.70)]

    @pytest.mark.asyncio
    async def test_run_scoped_clamp_and_dual_windows_propagate_to_pipeline(self) -> None:
        """Middleware applies run-scoped clamp to main pipeline while keeping separate summarizer window intact."""
        from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
            RUNTIME_CLAMPED_WINDOWS_KEY,
            resolve_llm_route_key,
        )
        from myrm_agent_harness.agent.context_management.infra.schemas import (
            MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY,
            SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY,
        )

        main_llm = SimpleNamespace(model="gw/main", api_base="https://gw.example/v1", max_input_tokens=1_000_000)
        lite_llm = SimpleNamespace(model="gw/lite", api_base="https://gw.example/v1", max_input_tokens=128_000)
        captured_meta: dict[str, object] = {}
        built_windows: list[int] = []

        class _CaptureProcessor(BaseProcessor):
            name = "capture"

            async def should_process(self, context: ProcessorContext) -> bool:
                return True

            async def process(self, context: ProcessorContext) -> ProcessorContext:
                captured_meta.update(context.metadata)
                return context

        def _fake_build_processors(**kwargs: object) -> list[BaseProcessor]:
            built_windows.append(int(kwargs["max_context_tokens"]))  # type: ignore[arg-type]
            return [_CaptureProcessor()]

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.build_default_processors",
                side_effect=_fake_build_processors,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.resolve_cache_ttl_prune_policy",
                return_value=SimpleNamespace(model_family="default", config=None),
            ),
        ):
            middleware = create_context_pipeline_middleware(
                llm=main_llm,  # type: ignore[arg-type]
                summarizer_llm=lite_llm,  # type: ignore[arg-type]
            )
            handler = AsyncMock(return_value=ModelResponse(result=[]))
            request = _request(
                main_llm,  # type: ignore[arg-type]
                context={
                    "chat_id": "chat-clamp",
                    "max_context_tokens": 1_000_000,
                    RUNTIME_CLAMPED_WINDOWS_KEY: {resolve_llm_route_key(main_llm): 200_000},  # type: ignore[arg-type]
                },
            )
            await middleware.awrap_model_call(request, handler)

        assert built_windows == [200_000]
        assert captured_meta[MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY] == 200_000
        assert captured_meta[SUMMARIZER_MAX_CONTEXT_TOKENS_METADATA_KEY] == 128_000

    @pytest.mark.asyncio
    async def test_failover_request_model_switches_active_llm_window_and_route_clamp(self) -> None:
        """After failover rebuilds the graph with a fallback model, middleware must track request.model."""
        from myrm_agent_harness.agent.context_management.infra.runtime_window_clamp import (
            RUNTIME_CLAMPED_WINDOWS_KEY,
            resolve_llm_route_key,
        )
        from myrm_agent_harness.agent.context_management.infra.schemas import (
            MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY,
        )

        primary_llm = SimpleNamespace(model="gemini/gemini-2.5-pro", api_base="https://gem.example/v1", max_input_tokens=1_000_000)
        fallback_llm = SimpleNamespace(model="ollama/qwen3:8b", api_base="http://localhost:11434", max_input_tokens=32_768)
        bound_fallback = SimpleNamespace(bound=fallback_llm)
        captured: dict[str, object] = {}
        built_windows: list[int] = []

        class _CaptureProcessor(BaseProcessor):
            name = "capture"

            async def should_process(self, context: ProcessorContext) -> bool:
                return True

            async def process(self, context: ProcessorContext) -> ProcessorContext:
                captured["llm"] = context.llm
                captured["model_name"] = context.metadata.get("model_name")
                captured["main_window"] = context.metadata.get(MAIN_LLM_MAX_CONTEXT_TOKENS_METADATA_KEY)
                return context

        def _fake_build_processors(**kwargs: object) -> list[BaseProcessor]:
            built_windows.append(int(kwargs["max_context_tokens"]))  # type: ignore[arg-type]
            return [_CaptureProcessor()]

        with (
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.build_default_processors",
                side_effect=_fake_build_processors,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware.resolve_cache_ttl_prune_policy",
                return_value=SimpleNamespace(model_family="default", config=None),
            ),
        ):
            middleware = create_context_pipeline_middleware(llm=primary_llm)  # type: ignore[arg-type]
            handler = AsyncMock(return_value=ModelResponse(result=[]))
            request = _request(
                bound_fallback,  # type: ignore[arg-type]
                context={
                    "chat_id": "chat-failover",
                    "max_context_tokens": 1_000_000,
                    RUNTIME_CLAMPED_WINDOWS_KEY: {resolve_llm_route_key(primary_llm): 65_536},  # type: ignore[arg-type]
                },
            )
            await middleware.awrap_model_call(request, handler)

        assert captured["llm"] is fallback_llm
        assert captured["model_name"] == "ollama/qwen3:8b"
        assert captured["main_window"] == 32_768
        assert built_windows == [32_768]

    @pytest.mark.asyncio
    async def test_notes_load_success_and_failure(self) -> None:
        llm = _mock_llm()
        pipeline = ContextPipeline([_NoOpProcessor()])
        notes_llm = _mock_llm()
        on_notes_load = AsyncMock(return_value='{"_meta": {"last_updated_message_idx": 0}, "progress": "notes"}')
        middleware = create_context_pipeline_middleware(
            llm=llm,
            pipeline=pipeline,
            session_notes_llm=notes_llm,
            on_notes_load=on_notes_load,
        )
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        await middleware.awrap_model_call(request, handler)
        on_notes_load.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_notes_load_exception_is_non_blocking(self) -> None:
        llm = _mock_llm()
        pipeline = ContextPipeline([_NoOpProcessor()])
        notes_llm = _mock_llm()
        on_notes_load = AsyncMock(side_effect=RuntimeError("db down"))
        middleware = create_context_pipeline_middleware(
            llm=llm,
            pipeline=pipeline,
            session_notes_llm=notes_llm,
            on_notes_load=on_notes_load,
        )
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        await middleware.awrap_model_call(request, handler)
        handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_resume_overflow_raises(self) -> None:
        llm = _mock_llm()
        pipeline = ContextPipeline([_NoOpProcessor()])
        middleware = create_context_pipeline_middleware(llm=llm, pipeline=pipeline)
        request = _request(
            llm,
            context={
                "chat_id": "chat-1",
                "max_context_tokens": 3,
                "is_resume": True,
            },
        )
        handler = AsyncMock()
        with pytest.raises(ValueError, match="Resume failed"):
            await middleware.awrap_model_call(request, handler)

    @pytest.mark.asyncio
    async def test_eco_mode_budget_pressure(self) -> None:
        llm = _mock_llm()
        seen: dict[str, object] = {}

        class _CapturePipeline:
            async def process(self, context: ProcessorContext) -> ProcessorContext:
                seen["eco_mode"] = context.metadata.get("eco_mode")
                return context

        middleware = create_context_pipeline_middleware(
            llm=llm,
            pipeline=_CapturePipeline(),  # type: ignore[arg-type]
            budget_pressure_fn=lambda: True,
        )
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        await middleware.awrap_model_call(request, handler)
        assert seen["eco_mode"] is True

    @pytest.mark.asyncio
    async def test_budget_pressure_exception_is_non_blocking(self) -> None:
        llm = _mock_llm()
        pipeline = ContextPipeline([_NoOpProcessor()])
        middleware = create_context_pipeline_middleware(
            llm=llm,
            pipeline=pipeline,
            budget_pressure_fn=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        await middleware.awrap_model_call(request, handler)
        handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_cache_ttl_prune_event_dispatched(self) -> None:
        llm = _mock_llm()
        pipeline = MagicMock()
        pipeline.process = AsyncMock(
            return_value=_result(
                tokens_saved=100,
                operations=["cache_ttl_prune"],
                metadata={"context_snapshot_path": "/tmp/snap.jsonl"},
            )
        )
        middleware = create_context_pipeline_middleware(llm=llm, pipeline=pipeline)
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        with patch(
            "myrm_agent_harness.utils.event_utils.dispatch_custom_event",
            new_callable=AsyncMock,
        ) as mock_dispatch:
            await middleware.awrap_model_call(request, handler)
        assert mock_dispatch.await_count >= 1
        assert mock_dispatch.await_args is not None
        first_payload = mock_dispatch.await_args.args[1]
        assert first_payload["step_key"] == "context_pruned"

    @pytest.mark.asyncio
    async def test_compress_event_dispatched(self) -> None:
        llm = _mock_llm()
        pipeline = MagicMock()
        pipeline.process = AsyncMock(
            return_value=_result(
                tokens_saved=500,
                operations=["compress"],
                metadata={"context_snapshot_path": "/tmp/snap.jsonl"},
            )
        )
        middleware = create_context_pipeline_middleware(llm=llm, pipeline=pipeline)
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        with patch(
            "myrm_agent_harness.utils.event_utils.dispatch_custom_event",
            new_callable=AsyncMock,
        ) as mock_dispatch:
            await middleware.awrap_model_call(request, handler)
        assert mock_dispatch.await_count >= 1
        handler.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_summary_persist_task_scheduled(self) -> None:
        llm = _mock_llm()
        pipeline = MagicMock()
        pipeline.process = AsyncMock(
            return_value=_result(
                tokens_saved=0,
                operations=[],
                structured_summary=SimpleNamespace(),
            )
        )
        on_summary_persist = AsyncMock()
        middleware = create_context_pipeline_middleware(
            llm=llm,
            pipeline=pipeline,
            on_summary_persist=on_summary_persist,
        )
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        await middleware.awrap_model_call(request, handler)
        import asyncio

        await asyncio.sleep(0.05)
        on_summary_persist.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_detector_records_prompt_state(self) -> None:
        llm = _mock_llm()
        pipeline = ContextPipeline([_NoOpProcessor()])
        middleware = create_context_pipeline_middleware(llm=llm, pipeline=pipeline)
        detector = MagicMock()
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        with patch(
            "myrm_agent_harness.agent.context_management.infra.cache_break_detector._detector_var",
            SimpleNamespace(get=lambda: detector),
        ):
            await middleware.awrap_model_call(request, handler)
        detector.record_prompt_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_ensure_tool_pair_integrity_reruns(self) -> None:
        llm = _mock_llm()
        pipeline = MagicMock()
        # AIMessage with a tool call but no matching ToolMessage — integrity
        # guard must drop the orphan call, so guarded_messages is not the same object.
        messages = [
            HumanMessage(content="run"),
            AIMessage(
                content="",
                tool_calls=[{"id": "call_1", "name": "bash_code_execute_tool", "args": {}}],
            ),
        ]
        pipeline.process = AsyncMock(return_value=_result(messages))
        middleware = create_context_pipeline_middleware(llm=llm, pipeline=pipeline)
        request = _request(llm)
        handler = AsyncMock(return_value=ModelResponse(result=[]))
        await middleware.awrap_model_call(request, handler)
        handler.assert_awaited_once()


class TestHelpers:
    def test_count_tool_calls(self) -> None:
        messages = [
            HumanMessage(content="a"),
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "1", "name": "bash_code_execute_tool", "args": {}},
                    {"id": "2", "name": "bash_code_execute_tool", "args": {}},
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[{"id": "3", "name": "bash_code_execute_tool", "args": {}}],
            ),
            ToolMessage(content="ok", tool_call_id="1"),
            HumanMessage(content="b"),
        ]
        assert _count_tool_calls(messages) == 3

    def test_count_tool_calls_ignores_non_ai(self) -> None:
        messages = [
            HumanMessage(content="a"),
            ToolMessage(content="ok", tool_call_id="1"),
        ]
        assert _count_tool_calls(messages) == 0

    def test_extract_last_message_db_id_dict_context(self) -> None:
        request = _request(_mock_llm(), context={"last_message_db_id": 42})
        assert _extract_last_message_db_id(request) == "42"

    def test_extract_last_message_db_id_missing(self) -> None:
        request = _request(_mock_llm())
        assert _extract_last_message_db_id(request) is None

    def test_extract_last_message_db_id_no_runtime(self) -> None:
        llm = _mock_llm()
        request = ModelRequest(model=llm, messages=[HumanMessage(content="hi")])
        assert _extract_last_message_db_id(request) is None

    @pytest.mark.asyncio
    async def test_safe_persist_summary_success(self) -> None:
        callback = AsyncMock()
        result = _result(tokens_saved=100, structured_summary=SimpleNamespace())
        await _safe_persist_summary(callback, "chat-1", result)
        callback.assert_awaited_once_with(
            chat_id="chat-1",
            summary=result.structured_summary,
            before_message_id="",
            tokens_saved=100,
        )

    @pytest.mark.asyncio
    async def test_safe_persist_summary_failure(self) -> None:
        callback = AsyncMock(side_effect=RuntimeError("db down"))
        result = _result(tokens_saved=100, structured_summary=SimpleNamespace())
        await _safe_persist_summary(callback, "chat-1", result)
        callback.assert_awaited_once()
