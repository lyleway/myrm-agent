"""TransportChatModel synchronous generation and streaming mixin.

[INPUT]
- adapters.chat_model.exceptions (POS: EmptyChoicesError / EmptyStreamError)
- adapters.stream_aggregator / adapters.streaming (POS: stream aggregation)
- adapters.chat_model.usage_recording (POS: usage/cost/ledger recording shared with the async path)

[OUTPUT]
- TransportChatModelSyncMixin: _generate, _stream, empty-response retry, usage recording

[POS]
Synchronous LLM generation and streaming path for TransportChatModel, including empty-response retry
and unified token-usage recording for both streaming and non-streaming calls.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from langchain_core.language_models.chat_models import generate_from_stream
from langchain_core.messages import (
    AIMessageChunk,
    BaseMessage,
    BaseMessageChunk,
    FunctionMessageChunk,
    HumanMessageChunk,
    SystemMessageChunk,
    ToolCallChunk,
)
from langchain_core.outputs import ChatGenerationChunk, ChatResult

from myrm_agent_harness.core.config.wire import WireProtocol
from myrm_agent_harness.toolkits.llms.adapters.chat_model.exceptions import (
    EmptyChoicesError,
    EmptyStreamError,
)
from myrm_agent_harness.toolkits.llms.adapters.chat_model.usage_recording import (
    record_non_stream_usage,
    record_usage,
)
from myrm_agent_harness.toolkits.llms.adapters.metrics import EmptyRetryMetrics
from myrm_agent_harness.toolkits.llms.adapters.stream_aggregator import (
    StreamAggregator,
    finalize_stream,
)
from myrm_agent_harness.toolkits.llms.adapters.streaming import (
    build_tool_call_chunks,
)
from myrm_agent_harness.toolkits.llms.adapters.wire.anthropic_params import (
    apply_anthropic_messages_params,
)
from myrm_agent_harness.toolkits.llms.adapters.wire.invocation import (
    invoke_responses_sync,
    stream_responses_sync,
)
from myrm_agent_harness.toolkits.llms.adapters.xml_stream_buffer import XmlStreamBuffer

logger = logging.getLogger(__name__)


class TransportChatModelSyncMixin:
    if TYPE_CHECKING:
        # Attributes and sibling-mixin methods defined on the TransportChatModel aggregate
        # root; declared here so mypy understands the composition-mixin pattern.
        api_base: str | None
        client: Any
        model: str
        model_name: str | None
        streaming: bool
        empty_retry_enabled: bool
        empty_retry_max_attempts: int
        empty_retry_delay: float
        _retry_metrics: EmptyRetryMetrics
        _create_chat_result: Callable[..., ChatResult]
        _convert_response_to_dict: Callable[..., dict[str, Any]]
        _extract_tool_context_from_kwargs: Callable[..., tuple[list[str] | None, dict[str, dict[str, Any]] | None]]
        _create_message_dicts: Callable[..., tuple[list[dict[str, Any]], dict[str, Any]]]
        _apply_output_budget: Callable[..., None]
        _wire_for: Callable[..., WireProtocol]
        _chat_messages: Callable[..., list[dict[str, Any]]]
        _recover_output_cap: Callable[..., bool]
        _recover_cache_markers: Callable[..., bool]

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        should_stream = kwargs.pop("streaming", self.streaming)
        if should_stream:
            stream_iter = self._stream(messages, stop=stop, run_manager=run_manager, **kwargs)
            return generate_from_stream(stream_iter)

        available_tools, tool_schemas = self._extract_tool_context_from_kwargs(kwargs)
        message_dicts, params = self._create_message_dicts(messages, stop)

        # Filter out internal LangChain parameters that shouldn't be passed to the transport
        filtered_kwargs = {k: v for k, v in kwargs.items() if k != "ls_structured_output_format"}

        params = {**params, **filtered_kwargs}
        self._apply_output_budget(params)

        max_attempts = self.empty_retry_max_attempts if self.empty_retry_enabled else 1
        last_error: Exception | None = None

        for attempt in range(max_attempts):
            try:
                started = time.perf_counter()
                wire_protocol = self._wire_for(params)
                if wire_protocol == "responses":
                    response = invoke_responses_sync(self.client, message_dicts, params)
                else:
                    call_params = (
                        apply_anthropic_messages_params(params) if wire_protocol == "anthropic_messages" else params
                    )
                    response = self.client.completion(messages=self._chat_messages(message_dicts), **call_params)
                    response = self._convert_response_to_dict(response)
                result = self._create_chat_result(response, available_tools, tool_schemas)

                duration_ms = (time.perf_counter() - started) * 1000
                from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

                self._record_non_stream_usage(
                    response,
                    model_name=self.model_name or self.model,
                    duration_ms=duration_ms,
                    sent_estimated_tokens=estimate_messages_tokens(messages) if response.get("usage") else None,
                )

                # Update metrics: success after retry
                if attempt > 0:
                    self._retry_metrics.sync_success_after_retry += 1

                return result

            except EmptyChoicesError as e:
                last_error = e
                self._retry_metrics.sync_retry_count += 1

                if attempt < max_attempts - 1:
                    logger.warning(f" Empty choices (attempt {attempt + 1}), retrying...")
                    delay_ms = self.empty_retry_delay * 1000
                    self._retry_metrics.total_retry_delay_ms += delay_ms
                    time.sleep(self.empty_retry_delay)
                else:
                    logger.error(f" Empty choices after {max_attempts} attempts.")
            except Exception as e:
                from myrm_agent_harness.toolkits.llms.adapters.gateway_normalizer import (
                    is_gateway_param_rejection,
                    sanitize_gateway_params_on_400,
                )
                from myrm_agent_harness.toolkits.llms.adapters.image_payload_evictor import (
                    emergency_evict,
                    emergency_evict_from_message_dicts,
                )
                from myrm_agent_harness.toolkits.llms.errors.classifier import (
                    is_context_overflow,
                    is_payload_overflow,
                )

                if is_payload_overflow(e) and attempt < max_attempts - 1:
                    evicted = emergency_evict_from_message_dicts(
                        message_dicts, target_bytes=4 * 1024 * 1024, force_shrink=True
                    )
                    evicted_msgs = emergency_evict(messages, target_bytes=4 * 1024 * 1024, force_shrink=True)
                    if evicted > 0 or evicted_msgs > 0:
                        logger.warning(
                            f" Sync payload overflow 400/413 intercepted: evicted {max(evicted, evicted_msgs)} historical images, retrying (attempt {attempt + 1})"
                        )
                        continue

                if is_gateway_param_rejection(e) and attempt < max_attempts - 1:
                    stripped = sanitize_gateway_params_on_400(
                        params, e, model=self.model_name or self.model, base_url=str(self.api_base or "")
                    )
                    if stripped:
                        logger.warning(
                            f" Gateway rejected params {stripped}, retrying without them (attempt {attempt + 1})"
                        )
                        continue

                if attempt < max_attempts - 1 and self._recover_cache_markers(e, message_dicts):
                    continue

                if attempt < max_attempts - 1 and self._recover_output_cap(e, params):
                    continue

                if is_context_overflow(e):
                    logger.warning(" Context overflow, fast-failing to trigger compression.")
                    raise e

                model_name = self.model_name or self.model
                logger.error(f" Model call failed: {type(e).__name__} - {e!s} (Model: {model_name})")
                raise

        if last_error:
            raise last_error
        raise RuntimeError("Unexpected error in _generate retry loop")

    def _process_chunk(
        self,
        chunk: Any,
        default_chunk_class: type[BaseMessageChunk],
        *,
        emit_tool_call_chunks: bool = True,
    ) -> tuple[ChatGenerationChunk | None, type[BaseMessageChunk]]:
        """Process a single streaming response chunk into a ChatGenerationChunk."""
        if not isinstance(chunk, dict):
            try:
                chunk = chunk.model_dump()
            except Exception:
                return None, default_chunk_class

        if not chunk or len(chunk.get("choices", [])) == 0:
            return None, default_chunk_class

        delta = chunk["choices"][0]["delta"]
        role = delta.get("role")
        content = delta.get("content") or ""

        # Non-standard OpenAI gateway fallback: reasoning_content, reasoning, thinking, thoughts, etc.
        from myrm_agent_harness.toolkits.llms.adapters.streaming import extract_reasoning_payload, extract_replay_state

        reasoning_content = extract_reasoning_payload(delta)
        additional_kwargs: dict[str, object] = extract_replay_state(delta)
        if reasoning_content:
            additional_kwargs["reasoning_content"] = reasoning_content

        # Use keyword argument content= since BaseMessageChunk rejects positional args
        msg_chunk: BaseMessageChunk
        if role == "user" or default_chunk_class == HumanMessageChunk:
            msg_chunk = HumanMessageChunk(content=content)
        elif role == "assistant" or default_chunk_class == AIMessageChunk:
            tool_call_chunks: list[ToolCallChunk] = []
            raw_tool_calls = delta.get("tool_calls")
            if emit_tool_call_chunks:
                tool_call_chunks = build_tool_call_chunks(raw_tool_calls)
            msg_chunk = AIMessageChunk(
                content=content,
                tool_call_chunks=tool_call_chunks,
                additional_kwargs=additional_kwargs if additional_kwargs else {},
            )
        elif role == "system" or default_chunk_class == SystemMessageChunk:
            msg_chunk = SystemMessageChunk(content=content)
        elif role == "function" or default_chunk_class == FunctionMessageChunk:
            function_call = delta.get("function_call")
            func_args = function_call.get("arguments", "") if function_call else ""
            func_name = function_call.get("name", "") if function_call else ""
            msg_chunk = FunctionMessageChunk(content=func_args, name=func_name)
        else:
            # Any other combination (unknown role with a non-standard chunk class)
            # falls through here: the standard classes are all matched above, so
            # only the generic construction remains.
            msg_chunk = default_chunk_class(content=content, type=default_chunk_class.__name__)

        return ChatGenerationChunk(message=msg_chunk), msg_chunk.__class__

    def _record_usage(
        self,
        usage: Any,
        *,
        model_name: str = "",
        duration_ms: float | None = None,
        ttft_ms: float | None = None,
        finish_reason: str = "",
        sent_estimated_tokens: int | None = None,
    ) -> None:
        """Record token usage, cost, and latency (see ``usage_recording.record_usage``)."""
        record_usage(
            self,
            usage,
            model_name=model_name,
            duration_ms=duration_ms,
            ttft_ms=ttft_ms,
            finish_reason=finish_reason,
            sent_estimated_tokens=sent_estimated_tokens,
        )

    def _record_non_stream_usage(
        self,
        response: Mapping[str, Any],
        *,
        model_name: str,
        duration_ms: float,
        sent_estimated_tokens: int | None = None,
    ) -> None:
        """Record usage and finish reason for a non-streaming response."""
        record_non_stream_usage(
            self,
            response,
            model_name=model_name,
            duration_ms=duration_ms,
            sent_estimated_tokens=sent_estimated_tokens,
        )

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:

        available_tools, tool_schemas = self._extract_tool_context_from_kwargs(kwargs)
        message_dicts, params = self._create_message_dicts(messages, stop)
        params = {
            **params,
            **kwargs,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        self._apply_output_budget(params)

        max_attempts = self.empty_retry_max_attempts if self.empty_retry_enabled else 1
        last_error: Exception | None = None

        for attempt in range(max_attempts):
            agg: StreamAggregator | None = None
            try:
                agg = StreamAggregator(AIMessageChunk, messages)
                xml_content_buffer = XmlStreamBuffer()
                xml_reasoning_buffer = XmlStreamBuffer()

                wire_protocol = self._wire_for(params)
                if wire_protocol == "responses":
                    stream_source = stream_responses_sync(self.client, message_dicts, params)
                else:
                    call_params = (
                        apply_anthropic_messages_params(params) if wire_protocol == "anthropic_messages" else params
                    )
                    stream_source = self.client.completion(messages=self._chat_messages(message_dicts), **call_params)

                for chunk in agg.track(stream_source):
                    chunk_dict = agg.ingest_raw_chunk(chunk)
                    if chunk_dict is None:
                        continue
                    agg.aggregate_tool_calls_from_dict(chunk_dict)

                    cg_chunk, new_class = self._process_chunk(
                        chunk_dict,
                        agg.default_chunk_class,
                        emit_tool_call_chunks=False,
                    )
                    if cg_chunk:
                        agg.on_generation_chunk(cg_chunk, new_class)

                        # Filter content and reasoning_content through DSML buffer before yielding
                        raw_content = str(cg_chunk.message.content) if cg_chunk.message.content else ""
                        safe_content = xml_content_buffer.process(raw_content)

                        additional_kwargs = dict(getattr(cg_chunk.message, "additional_kwargs", {}))
                        raw_reasoning = additional_kwargs.get("reasoning_content", "")
                        safe_reasoning = xml_reasoning_buffer.process(str(raw_reasoning)) if raw_reasoning else ""

                        if safe_content or safe_reasoning or getattr(cg_chunk.message, "tool_call_chunks", []):
                            msg_dict = dict(cg_chunk.message)
                            msg_dict.pop("type", None)
                            msg_dict["content"] = safe_content
                            if "additional_kwargs" in msg_dict:
                                ak = dict(msg_dict["additional_kwargs"])
                                if safe_reasoning:
                                    ak["reasoning_content"] = safe_reasoning
                                elif "reasoning_content" in ak:
                                    del ak["reasoning_content"]
                                msg_dict["additional_kwargs"] = ak

                            safe_chunk = cg_chunk.message.__class__(**msg_dict)
                            safe_cg_chunk = ChatGenerationChunk(message=safe_chunk)
                            if run_manager:
                                run_manager.on_llm_new_token(safe_content, chunk=safe_cg_chunk)
                            yield safe_cg_chunk

                if agg.is_empty:
                    raise EmptyStreamError(f"Stream produced no chunks. Model: {self.model_name or self.model}")

                # Flush buffers at the end of the stream
                flushed_content = xml_content_buffer.flush()
                flushed_reasoning = xml_reasoning_buffer.flush()
                if flushed_content or flushed_reasoning:
                    msg_dict = {"content": flushed_content}
                    if flushed_reasoning:
                        msg_dict["additional_kwargs"] = {"reasoning_content": flushed_reasoning}
                    safe_chunk = agg.default_chunk_class(**msg_dict)
                    safe_cg_chunk = ChatGenerationChunk(message=safe_chunk)
                    if run_manager:
                        run_manager.on_llm_new_token(flushed_content, chunk=safe_cg_chunk)
                    yield safe_cg_chunk

                result = finalize_stream(
                    agg,
                    tool_schemas,
                    self.model_name or self.model,
                    is_async=False,
                    record_usage_fn=self._record_usage,
                    available_tools=available_tools,
                )
                if result.final_tool_chunk:
                    if run_manager:
                        run_manager.on_llm_new_token("", chunk=result.final_tool_chunk)
                    yield result.final_tool_chunk
                else:
                    # Yield an empty chunk so LangGraph's messages stream triggers
                    # one more dispatch cycle, allowing get_pending_token_events()
                    # to capture the usage recorded by finalize_stream above.
                    sentinel = ChatGenerationChunk(message=AIMessageChunk(content=""))
                    yield sentinel

                if attempt > 0:
                    self._retry_metrics.stream_success_after_retry += 1
                # Success path: clear a stale retry error so the loop-exit raise
                # below only fires when every attempt failed.
                last_error = None
                break

            except EmptyStreamError as e:
                last_error = e
                self._retry_metrics.stream_retry_count += 1
                if attempt < max_attempts - 1:
                    logger.warning(f" Empty stream (attempt {attempt + 1}), retrying...")
                    self._retry_metrics.total_retry_delay_ms += self.empty_retry_delay * 1000
                    time.sleep(self.empty_retry_delay)
                else:
                    logger.error(f" Empty stream after {max_attempts} attempts.")
            except Exception as e:
                from myrm_agent_harness.toolkits.llms.adapters.gateway_normalizer import (
                    is_gateway_param_rejection,
                    sanitize_gateway_params_on_400,
                )
                from myrm_agent_harness.toolkits.llms.adapters.image_payload_evictor import (
                    emergency_evict,
                    emergency_evict_from_message_dicts,
                )
                from myrm_agent_harness.toolkits.llms.errors.classifier import (
                    is_context_overflow,
                    is_payload_overflow,
                )

                # A retry restarts the stream, so it is only safe while the consumer has received nothing yet.
                can_retry = attempt < max_attempts - 1 and (agg is None or agg.chunk_count == 0)

                if can_retry and is_payload_overflow(e):
                    evicted = emergency_evict_from_message_dicts(
                        message_dicts, target_bytes=4 * 1024 * 1024, force_shrink=True
                    )
                    evicted_msgs = emergency_evict(messages, target_bytes=4 * 1024 * 1024, force_shrink=True)
                    if evicted > 0 or evicted_msgs > 0:
                        logger.warning(
                            f" Sync streaming payload overflow 400/413 intercepted: evicted/downsampled {max(evicted, evicted_msgs)} images, retrying (attempt {attempt + 1})"
                        )
                        continue

                if can_retry and is_gateway_param_rejection(e):
                    stripped = sanitize_gateway_params_on_400(
                        params, e, model=self.model_name or self.model, base_url=str(self.api_base or "")
                    )
                    if stripped:
                        logger.warning(
                            f" Sync streaming gateway rejected params {stripped}, retrying without them (attempt {attempt + 1})"
                        )
                        continue

                if can_retry and self._recover_cache_markers(e, message_dicts):
                    continue

                if can_retry and self._recover_output_cap(e, params):
                    continue

                if is_context_overflow(e):
                    logger.warning(" Context overflow, fast-failing to trigger compression.")
                    raise e

                logger.error(
                    f" Model sync streaming failed: {type(e).__name__} - {e!s} (Model: {self.model_name or self.model})"
                )
                raise

        if last_error:
            raise last_error
