"""Pump generated SSE chunks into the global stream buffer.

[INPUT]
- app.services.agent.stream_session.stream_chunks::generate_cancellable_stream (POS: Agent 流式 SSE chunk 编排：凭据注入、三轨 gap 预检、Vision fallback，委托 loop/finalize)
- app.services.agent.stream_session.stream_session_types::AgentStreamSession (POS: 单回合会话状态)
- app.services.agent.streaming_support.sse_helpers::error_sse (POS: SSE 事件辅助层。提供 SSE 事件解析与错误格式化)
- app.schemas.streaming::SSEEnvelope (POS: 业务层 SSE 序列化防腐层。保证发送给前端的每个 chunk 符合统一类型)
- app.services.project.orchestrator::project_orchestrator (POS: 项目并发控制。确保同一个项目的多个 Agent 不会并发修改工作区文件)
- app.services.agent.stream_session.away_notice::record_away_outcome (POS: how a turn that outlived its client ended, announced once)
- app.services.agent.stream_session.session_reservation::release_unstreamed_reservation (POS: clears the reservation of one turn, by its message id, that the stream never took over, and reopens a resume's interrupt)
- myrm_agent_harness.agent.streaming.stream_buffer::ResilientStreamBuffer (POS: Harness engine-layer SSE reconnect replay buffer)
- myrm_agent_harness.utils.runtime.cancellation::CancellationToken (POS: Cancellation token mechanism. Provides request-level cancellation state management with graceful async cancellation support.)

[OUTPUT]
- pump_to_buffer: run a turn's SSE stream into its replay buffer, serialize turns per project, and notify the user when a long-running turn ends after the client left

[POS]
Background pump of an E1 turn: owns the turn from the project turn-lock wait to the delayed buffer cleanup.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from app.services.agent.stream_session.away_notice import record_away_outcome
from app.services.agent.stream_session.session_reservation import release_unstreamed_reservation
from app.services.agent.stream_session.stream_chunks import generate_cancellable_stream
from app.services.agent.stream_session.stream_session_types import AgentStreamSession
from app.services.agent.streaming_support.sse_helpers import error_sse

if TYPE_CHECKING:
    from myrm_agent_harness.agent.streaming.stream_buffer import ResilientStreamBuffer
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

    from app.services.project.orchestrator import ProjectOrchestrator

logger = logging.getLogger(__name__)


async def _acquire_guarded(
    orch: ProjectOrchestrator,
    project_id: str,
    cancel_token: CancellationToken,
) -> None:
    """Acquire the project turn lock while reacting to user cancel/disconnect.

    ``asyncio.Lock.acquire()`` does not observe the request cancellation token,
    so a turn queued behind another agent could stay blocked for minutes after
    the user cancels. Poll in short slices and abort as soon as the token fires
    (1s worst-case cancellation latency, lock ownership is safe on Python 3.12+).
    """
    while True:
        if cancel_token.is_cancelled:
            raise asyncio.CancelledError
        try:
            await asyncio.wait_for(orch.acquire(project_id), timeout=1.0)
            return
        except asyncio.TimeoutError:
            continue


async def _is_client_detached(session: AgentStreamSession) -> bool:
    """True when the client is disconnected or no frontend listeners are attached."""
    if session.collector.has_subscribers:
        return False
    return await session.http_request.is_disconnected()


async def pump_to_buffer(session: AgentStreamSession, buffer: ResilientStreamBuffer) -> None:
    from app.schemas.streaming import SSEEnvelope
    from app.services.project.orchestrator import project_orchestrator

    message_id = session.request.message_id

    project_id = getattr(session.params, "project_id", None)

    if project_id and project_orchestrator.is_locked(project_id):
        waiting_msg = SSEEnvelope.from_any(
            {
                "type": "status",
                "messageId": message_id,
                "step_key": "waiting_for_turn",
                "status": "waiting",
                "data": {"message": "Waiting for other agents in the project to finish..."},
            }
        ).to_sse_chunk()
        await buffer.append(waiting_msg)

    stream_had_error = False
    lock_acquired = False
    try:
        if project_id:
            await _acquire_guarded(
                project_orchestrator,
                project_id,
                session.cancel_token,
            )
            lock_acquired = True

            cleared_msg = SSEEnvelope.from_any(
                {
                    "type": "status",
                    "messageId": message_id,
                    "step_key": "waiting_for_turn_clear",
                    "status": "success",
                }
            ).to_sse_chunk()
            await buffer.append(cleared_msg)

        async for chunk in generate_cancellable_stream(session):
            if chunk.strip():
                session.last_activity_monotonic = time.monotonic()
                if not stream_had_error and '"type": "error"' in chunk:
                    stream_had_error = True
                await buffer.append(chunk)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        stream_had_error = True
        logger.error("Error pumping stream to buffer: %s", e, exc_info=True)
        await buffer.append(error_sse("Stream interrupted", message_id))
    finally:
        if project_id and lock_acquired:
            project_orchestrator.release(project_id)
        if session.request.chat_id:
            release_unstreamed_reservation(
                session.request.chat_id,
                message_id=message_id,
                was_resume=session.request.resume_value is not None,
            )
        await buffer.end_stream()

        # A long-running or detached turn keeps going after its client left; tell the user once it ends.
        try:
            now_mono = time.monotonic()
            turn_duration = (now_mono - session.stream_started_at_monotonic) if session.stream_started_at_monotonic > 0 else 0.0
            is_long_turn = turn_duration >= 30.0

            if is_long_turn and not session.cancel_token.is_cancelled and await _is_client_detached(session):
                await record_away_outcome(
                    chat_id=session.request.chat_id,
                    message_id=message_id,
                    failed=stream_had_error or session.had_fatal_error,
                )
        except Exception as e:
            logger.error("Offline Guardian notification error: %s", e)

        async def _delayed_remove() -> None:
            try:
                await asyncio.sleep(300)
                await session.registry.remove(message_id, buffer)
            except asyncio.CancelledError:
                pass

        task = asyncio.create_task(
            _delayed_remove(),
            name=f"buffer_cleanup_{message_id}",
        )
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() and t.exception() else None)
