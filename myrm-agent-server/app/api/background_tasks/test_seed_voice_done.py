"""Local-only voice background task seed for Chrome E2E.

[INPUT]
- .test_fixtures::_ensure_e2e_chat (POS: create a local e2e web chat)
- app.core.channel_bridge.setup::get_background_task_handler (POS: the handler that owns the system board)
- app.services.kanban::KanbanService (POS: stores the blocked task the panel lists)
- app.services.agent.agent_service::AgentService (POS: resolve default agent)
- app.core.channel_bridge.persistent_background::BACKGROUND_SOURCE_VOICE (POS: voice task source)
- app.services.kanban.event_publisher::emit_source_chat_done (POS: BACKGROUND_TASK_DONE publisher)
- app.services.kanban.task_runner.outcomes::APPROVAL_NEEDED_BLOCK_REASON (POS: why an unattended task stops for an approval)
- myrm_agent_harness.toolkits.kanban.types::BlockKind/KanbanTask/TaskPriority/TaskStatus (POS: Kanban DTOs)

[OUTPUT]
- POST /background-tasks/test/seed-voice-done: seed a completed voice Kanban task and
  publish BACKGROUND_TASK_DONE through the real Kanban event publisher; with
  `blocked_first` the same task is told as blocked on an approval before it completes.
- POST /background-tasks/test/seed-voice-blocked: store a voice Kanban task that stopped for an
  approval on the system board, where the background tasks panel lists it.

[POS]
Voice background task E2E fixture. The running WebuiVoiceWorkNotifier appends the
result to the chat and broadcasts SYSTEM_NOTIFICATION (kind=voice_background_task_done)
over SSE — exactly what the WebUI voice-bg-done announcement consumes.
"""

from __future__ import annotations

import uuid
from dataclasses import replace

from fastapi import APIRouter, HTTPException

from app.config.deploy_mode import is_local_mode
from app.services.agent.agent_service import AgentService

from .test_fixtures import _ensure_e2e_chat

router = APIRouter()


@router.post("/test/seed-voice-done", include_in_schema=False)
async def seed_voice_done(blocked_first: bool = False) -> dict[str, str]:
    """Local dev/test only: seed a completed voice background task for Chrome E2E.

    Walks the real delivery path end to end: creates a web chat, then builds a
    voice Kanban task and publishes BACKGROUND_TASK_DONE via the real Kanban
    event publisher. The running WebuiVoiceWorkNotifier appends the result to
    the chat and broadcasts SYSTEM_NOTIFICATION (kind=voice_background_task_done)
    over SSE — exactly what the WebUI voice-bg-done announcement consumes.

    `blocked_first` seeds a task that stopped for an approval nobody could give,
    was allowed and went on: the chat is told once per outcome, blocked first.

    A KanbanTask is constructed in memory (no dispatcher wake) so the seed
    stays deterministic and does not start a real agent run.
    """
    if not is_local_mode():
        raise HTTPException(status_code=404, detail="Not found")

    from myrm_agent_harness.toolkits.kanban.types import (
        KANBAN_SOURCE_CHAT_METADATA_KEY,
        BlockKind,
        KanbanTask,
        TaskPriority,
        TaskStatus,
    )

    from app.core.channel_bridge.persistent_background import BACKGROUND_SOURCE_VOICE
    from app.services.kanban.event_publisher import emit_source_chat_done
    from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON

    agents, _total = await AgentService.get_agent_list(1, 100)
    agent_id = agents[0].id if agents else None

    chat_id = f"e2evoice{uuid.uuid4().hex[:10]}"
    await _ensure_e2e_chat(chat_id)

    task_id = f"voice-e2e-{uuid.uuid4().hex[:8]}"
    task = KanbanTask(
        task_id=task_id,
        board_id="e2e-voice-board",
        title="Voice E2E background task",
        description="E2E voice background task",
        status=TaskStatus.COMPLETED,
        priority=TaskPriority.NORMAL,
        agent_id=agent_id,
        result="E2E voice background task result",
        metadata={
            "background_source": BACKGROUND_SOURCE_VOICE,
            "channel": "realtime_voice",
            "chat_id": chat_id,
            "user_id": "local-user",
            "locale": "en",
            KANBAN_SOURCE_CHAT_METADATA_KEY: chat_id,
        },
    )

    if blocked_first:
        blocked = replace(
            task,
            status=TaskStatus.BLOCKED,
            block_kind=BlockKind.HUMAN,
            blocked_reason=APPROVAL_NEEDED_BLOCK_REASON,
        )
        emit_source_chat_done("task_blocked", blocked)
    emit_source_chat_done("task_completed", task)

    return {"chat_id": chat_id, "task_id": task_id, "board_id": task.board_id}


@router.post("/test/seed-voice-blocked", include_in_schema=False)
async def seed_voice_blocked() -> dict[str, str]:
    """Local dev/test only: store a voice background task that stopped for an approval nobody could give.

    Unlike ``seed-voice-done`` (events about an in-memory task), the task is stored on the system board with
    the metadata a handed-off voice turn carries, so ``GET /background-tasks`` lists it the way the panel shows
    a real one. A blocked task is not picked up by the dispatcher, so no agent run starts. Delete it through
    ``DELETE /kanban/tasks/{task_id}`` when the test is done.
    """
    if not is_local_mode():
        raise HTTPException(status_code=404, detail="Not found")

    from myrm_agent_harness.toolkits.kanban.types import KANBAN_SOURCE_CHAT_METADATA_KEY, BlockKind, TaskStatus

    from app.core.channel_bridge.persistent_background import BACKGROUND_SOURCE_VOICE
    from app.core.channel_bridge.setup import get_background_task_handler
    from app.services.kanban import KanbanService
    from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON

    handler = get_background_task_handler()
    if handler is None:
        raise HTTPException(status_code=503, detail="Background task handler not initialized")

    chat_id = f"e2evoice{uuid.uuid4().hex[:10]}"
    await _ensure_e2e_chat(chat_id)

    svc = KanbanService.get_instance()
    board_id = await handler._ensure_system_board()
    task = await svc.add_task(
        board_id=board_id,
        title="Voice E2E blocked task",
        description="Voice E2E blocked task",
        initial_status=TaskStatus.BLOCKED,
        metadata_patch={
            "background_source": BACKGROUND_SOURCE_VOICE,
            "channel": "voice_bridge",
            "chat_id": chat_id,
            "user_id": "local-user",
            "locale": "en",
            KANBAN_SOURCE_CHAT_METADATA_KEY: chat_id,
        },
    )
    task.blocked_reason = APPROVAL_NEEDED_BLOCK_REASON
    task.block_kind = BlockKind.HUMAN
    await svc.store.save_task(task)

    return {"chat_id": chat_id, "task_id": task.task_id, "board_id": board_id}
