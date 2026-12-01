"""Consume AgentExecutor event streams: progress, streaming text, interactive approvals, silence heartbeat.

[INPUT]
- app.channels.routing.router_host::RouterStreamHost (POS: the host attributes the mixin methods rely on)
- app.channels.routing.stream_metrics::stream_reply_span (POS: root span of one streamed reply)
- app.channels.routing.router_reassurance::run_reassurance_loop (POS: silence heartbeat that runs beside the stream)
- app.channels.routing.router_stream_scrubber / router_stream_throttle (POS: progress scrubbing, placeholder edit throttle)

[OUTPUT]
- RouterStreamMixin: stream consumption, throttled placeholder edits and approval message tracking of AgentRouter

[POS]
RouterStreamMixin composed into AgentRouter (router.py) via multiple inheritance;
methods constrain self via RouterStreamHost. One streamed reply is one trace: the
reply span (stream_metrics.stream_reply_span) wraps the whole consumption, so the
agent run and every edit nest below it, and streamed text events add no spans.
The silence heartbeat runs beside it (router_reassurance.py). Placeholder throttle
interval logic in router_stream_throttle.py (pure function, unit-testable). Logger
name consistent with router package.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import time

from myrm_agent_harness.infra.tracing import get_current_trace_id, trace_context
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
from myrm_agent_harness.utils.runtime.steering import SteeringToken

from app.channels.i18n import channel_t, get_text
from app.channels.routing.pending_approvals import PendingApproval, session_agent_id
from app.channels.routing.placeholder_strategy import DeferredPlaceholder
from app.channels.routing.router_constants import _MIN_PROGRESS_INTERVAL
from app.channels.routing.router_host import RouterStreamHost
from app.channels.routing.router_keys import routing_state_key
from app.channels.routing.router_reassurance import run_reassurance_loop
from app.channels.routing.router_stream_scrubber import (
    normalize_progress_stage,
    scrub_thinking_content,
)
from app.channels.routing.router_stream_throttle import (
    should_skip_throttled_placeholder_edit,
)
from app.channels.routing.stream_metrics import stream_reply_span
from app.channels.types import (
    InboundMessage,
    MessagePriority,
    OutboundMessage,
    ProgressUpdate,
    StreamingText,
    TopicContext,
)

logger = logging.getLogger("myrm.channels.routing.stream")


class RouterStreamMixin:
    """Mixin: throttled placeholder edits and approval message tracking during execute_stream."""

    async def _mark_deferred_placeholder_activity(self: RouterStreamHost, state_key: str) -> None:
        active = self._active_tasks.get(state_key)
        deferred = active.deferred_placeholder if active else None
        if isinstance(deferred, DeferredPlaceholder):
            await deferred.mark_activity()
            if active and deferred.placeholder_id:
                active.placeholder_id = deferred.placeholder_id

    async def _consume_executor_stream(
        self: RouterStreamHost,
        msg: InboundMessage,
        user_id: str,
        state_key: str,
        chat_id: str,
        *,
        cancel_token: CancellationToken | None = None,
        steering_token: SteeringToken | None = None,
        topic_context: TopicContext | None = None,
        hold_reply: bool = False,
    ) -> tuple[OutboundMessage | None, float]:
        """Consume execute_stream with unified StreamCoordinator and production-grade protections.

        Uses StreamCoordinator to orchestrate all streaming optimizations:
        - IncrementalEditor: tracks content changes for decision logic
        - AdaptiveThrottler: adapts update frequency to network conditions
        - BlockChunker: intelligent chunking with code fence protection
        - GracefulDegradation: smoothly reduces update frequency on failures
        - SessionRateLimiter: prevents single session from flooding updates

        ``hold_reply`` marks a reply that a human must approve before the chat sees it: its
        text is never edited into the placeholder while it is generated (progress updates
        still show). It is a separate flag because a resumed run may get no ``topic_context`` yet streams the same held reply.

        The whole consumption runs inside one reply span: the agent run and the edits nest
        below it, the trace id in the log lines is its trace id, and the session summary
        (update decisions, edits, failed edits) ends up on it, also when the stream fails
        or is stopped.

        Returns (result, last_progress_at) so the caller can enforce
        a minimum gap before the final edit.
        """
        with stream_reply_span(msg.channel) as reply_span:
            last_progress_at = 0.0
            result: OutboundMessage | None = None

            last_stream_at = 0.0
            edit_failures = 0
            should_fallback_to_new_message = False
            has_pending_approval = False

            metrics_key = f"{msg.channel}:{chat_id}:{msg.message_id}"
            trace_id = get_current_trace_id() or ""
            stream_state_key = routing_state_key(msg.channel, chat_id, msg.thread_id)
            self._stream_metrics.start_session(metrics_key, trace_id)
            self._progress_estimator.start_session(metrics_key, msg.content)

            reassurance_state: dict[str, float | int | str] = {
                "last_activity": time.monotonic(),
                "step_count": 0,
                "current_stage": "",
            }
            reassurance_task = asyncio.create_task(
                run_reassurance_loop(self._bus, msg, chat_id, reassurance_state),
            )

            try:
                async for event in self._executor.execute_stream(
                    msg,
                    user_id,
                    cancel_token=cancel_token,
                    steering_token=steering_token,
                    topic_context=topic_context,
                ):
                    reassurance_state["last_activity"] = time.monotonic()

                    if isinstance(event, ProgressUpdate):
                        cleaned_label = normalize_progress_stage(event.label)
                        reassurance_state["step_count"] = int(reassurance_state["step_count"]) + 1
                        reassurance_state["current_stage"] = cleaned_label
                        await self._mark_deferred_placeholder_activity(stream_state_key)
                        if event.quick_replies:
                            card_message_id = await self._send_interactive_progress(msg, chat_id, event)
                            self._pending_approvals.register(
                                stream_state_key,
                                PendingApproval(
                                    card_message_id or "", msg, user_id, session_agent_id(topic_context), event.session_key
                                ),
                                event.expiry,
                            )
                            has_pending_approval = True
                            last_progress_at = time.monotonic()
                            continue

                        new_ts = await self._try_throttled_edit(
                            self._resolve_live_placeholder_id(state_key),
                            cleaned_label,
                            last_progress_at,
                            _MIN_PROGRESS_INTERVAL,
                            msg.channel,
                            chat_id,
                        )
                        if new_ts is not None:
                            last_progress_at = new_ts

                    elif isinstance(event, StreamingText):
                        await self._mark_deferred_placeholder_activity(stream_state_key)
                        if hold_reply or should_fallback_to_new_message:
                            continue

                        cleaned_text, is_thinking = scrub_thinking_content(event.text)
                        if is_thinking and not cleaned_text:
                            continue  # only reasoning so far: nothing the reader should see yet
                        display_text = cleaned_text or event.text

                        decision = self._stream_coordinator.should_send_update(metrics_key, display_text, is_final=False)
                        self._stream_metrics.record_decision(metrics_key, decision.reason)

                        if not decision.should_send:
                            logger.debug(
                                "skip_stream_update session_key=%s reason=%s trace_id=%s",
                                metrics_key,
                                decision.reason,
                                trace_id,
                            )
                            continue

                        if not self._session_rate_limiter.can_update(metrics_key):
                            logger.warning(
                                "session_rate_limit_exceeded session_key=%s trace_id=%s update_count=%d",
                                metrics_key,
                                trace_id,
                                self._session_rate_limiter.get_update_count(metrics_key),
                            )
                            continue

                        self._session_rate_limiter.record_update(metrics_key)

                        progress_info = self._progress_estimator.estimate_progress(metrics_key, len(display_text))
                        final_display_text = display_text
                        if progress_info and progress_info.percentage < 95 and not is_thinking:
                            remaining_str = (
                                f" (~{progress_info.remaining_seconds}s left)" if progress_info.remaining_seconds else ""
                            )
                            final_display_text = f"{display_text}\n\n[{progress_info.percentage}%{remaining_str}]"

                        live_placeholder = self._resolve_live_placeholder_id(state_key)
                        success = await self._try_edit_with_retry(
                            msg.channel,
                            chat_id,
                            live_placeholder,
                            final_display_text,
                            metrics_key,
                            len(display_text),
                            msg=msg,
                        )

                        is_first = last_stream_at == 0.0
                        self._stream_metrics.record_edit(metrics_key, len(display_text), success, is_first=is_first)

                        if success:
                            last_stream_at = time.monotonic()
                            edit_failures = 0
                        else:
                            edit_failures += 1
                            if edit_failures >= 3:
                                should_fallback_to_new_message = True
                                logger.warning(
                                    "stream_edit_failed_fallback session_key=%s trace_id=%s consecutive_failures=%d",
                                    metrics_key,
                                    trace_id,
                                    edit_failures,
                                )
                                reply_span.add_event("fallback_to_new_message", {"consecutive_failures": edit_failures})

                    elif isinstance(event, OutboundMessage):
                        result = dataclasses.replace(
                            event,
                            thread_id=msg.thread_id,
                            reply_to_id=(
                                (msg.message_id or str(msg.metadata["message_id"]))
                                if msg.is_group and (msg.message_id or msg.metadata.get("message_id"))
                                else event.reply_to_id
                            ),
                        )
                        if should_fallback_to_new_message:
                            live_placeholder = self._resolve_live_placeholder_id(state_key)
                            if live_placeholder:
                                await self._fx.cleanup_placeholder(
                                    msg.channel,
                                    chat_id,
                                    live_placeholder,
                                    " [Streaming interrupted]",
                                )
            finally:
                reassurance_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reassurance_task
                self._stream_metrics.end_session(metrics_key)
                self._stream_coordinator.cleanup(metrics_key)
                self._progress_estimator.cleanup(metrics_key)

            if has_pending_approval:
                result = None

            last_edit_at = max(last_progress_at, last_stream_at)
            if result:
                logger.info(
                    "stream_completed session_key=%s trace_id=%s content_length=%d",
                    metrics_key,
                    trace_id,
                    len(result.content),
                )
            else:
                logger.warning(
                    "stream_completed_without_result session_key=%s trace_id=%s",
                    metrics_key,
                    trace_id,
                )
            return result, last_edit_at

    async def _send_interactive_progress(
        self: RouterStreamHost,
        msg: InboundMessage,
        chat_id: str,
        progress: ProgressUpdate,
    ) -> str | None:
        """Send a standalone message with quick_replies for interactive progress.

        Used for tool approval prompts: the text shows the approval request,
        and quick_replies provide /approve and /deny buttons. For reaction-
        capable channels, also append a reaction hint (a catalog message)
        mirroring the emoji decision model recognised by ``parse_approval_command``:
        👍 once · ♾️ always · 👎 deny. A group's hint leaves out ♾️: an
        always-answer from a group approves once, so the card does not offer it.

        Everyone who can read the chat can read the prompt, so it carries the
        answer buttons only, never a link that grants access to this instance.

        Returns the platform message_id for later editing (approval lifecycle).
        """
        content = progress.label
        channel_obj = self._bus.get_channel(msg.channel)
        if channel_obj and getattr(channel_obj.capabilities, "reactions", False):
            hint_key = "approval_reaction_hint_group" if msg.is_group else "approval_reaction_hint"
            content += f"\n\n{get_text(msg, hint_key)}"

        reply = OutboundMessage(
            channel=msg.channel,
            recipient_id=chat_id,
            content=content,
            user_id=msg.user_id or "",
            quick_replies=progress.quick_replies,
            thread_id=msg.thread_id,
            reply_to_id=(
                (msg.message_id or str(msg.metadata["message_id"]))
                if msg.is_group and (msg.message_id or msg.metadata.get("message_id"))
                else msg.reply_to_id
            ),
            priority=MessagePriority.SYSTEM,
        )
        return await self._bus.send_tracked(reply)

    async def _try_throttled_edit(
        self: RouterStreamHost,
        placeholder_id: str | None,
        content: str,
        last_edit_at: float,
        min_interval: float,
        channel: str,
        chat_id: str,
    ) -> float | None:
        """Try to edit placeholder with throttling.

        Returns new timestamp if edited, None if skipped/no placeholder.
        """
        if not placeholder_id:
            return None

        now = time.monotonic()
        if should_skip_throttled_placeholder_edit(now, last_edit_at, min_interval):
            return None

        await self._fx.edit_progress(channel, chat_id, placeholder_id, content)
        return now

    async def _try_edit_with_retry(
        self: RouterStreamHost,
        channel: str,
        chat_id: str,
        placeholder_id: str | None,
        content: str,
        metrics_key: str,
        full_text_length: int,
        max_retries: int = 3,
        *,
        msg: InboundMessage | None = None,
    ) -> bool:
        """Try to edit with RetryPolicy and circuit breaker protection.

        Uses RetryPolicy for clean retry logic with span tracing.

        Args:
            channel: Channel identifier
            chat_id: Chat identifier
            placeholder_id: Placeholder message ID
            content: Content to send (may include progress UI)
            metrics_key: Session key for metrics
            full_text_length: Full text length for metrics
            max_retries: Maximum retry attempts (default: 3)

        Returns:
            True if successful, False after all retries exhausted or circuit open
        """
        if not placeholder_id:
            return False

        with trace_context(
            "myrm.channels.stream",
            "edit_with_retry",
            {
                "session_key": metrics_key,
                "channel": channel,
                "content_length": len(content),
                "full_text_length": full_text_length,
                "max_retries": max_retries,
            },
        ) as span:

            async def edit_operation() -> bool:
                """Single edit operation with metrics and degradation recording."""
                edit_start = time.perf_counter()
                span.add_event("api_call_start")

                success = await self._fx.edit_progress(channel, chat_id, placeholder_id, content)
                edit_latency_s = time.perf_counter() - edit_start
                edit_latency_ms = edit_latency_s * 1000

                span.add_event(
                    "api_call_end",
                    {
                        "latency_ms": edit_latency_ms,
                        "success": success,
                    },
                )
                span.set_attribute("api.latency_ms", edit_latency_ms)

                self._stream_coordinator.record_send_latency(edit_latency_s)
                self._stream_metrics.record_api_latency(metrics_key, edit_latency_ms)

                full_text_bytes = full_text_length * 3
                self._stream_metrics.record_transmission(metrics_key, full_text_bytes, full_text_bytes)

                if success:
                    self._degradation_controller.record_success()
                else:
                    self._degradation_controller.record_failure()
                    raise RuntimeError("Edit operation returned False")

                return success

            async def on_retry(attempt: int, delay: float) -> None:
                """UI feedback callback for retry attempts."""
                retry_suffix = (
                    get_text(
                        msg,
                        "placeholder_retrying",
                        attempt=attempt,
                        max_retries=max_retries,
                    )
                    if msg is not None
                    else channel_t(
                        None,
                        "placeholder_retrying",
                        attempt=attempt,
                        max_retries=max_retries,
                    )
                )
                retry_content = f"{content}{retry_suffix}"
                try:
                    await self._fx.edit_progress(channel, chat_id, placeholder_id, retry_content)
                except Exception:
                    pass
                span.add_event(
                    "retry_feedback_shown",
                    {
                        "attempt": attempt,
                        "delay_seconds": delay,
                    },
                )

            result = await self._retry_policy.execute(
                operation=edit_operation,
                session_key=metrics_key,
                on_retry_callback=on_retry,
            )

            span.set_attribute("final_success", result.success)
            span.set_attribute("final_attempts", result.attempts)
            span.set_attribute("total_delay_s", result.total_delay)

            return result.success
