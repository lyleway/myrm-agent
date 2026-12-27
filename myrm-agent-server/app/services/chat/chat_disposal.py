"""Teardown of everything a flushed, deleted or purged chat leaves behind outside its database rows.

[INPUT]
- myrm_agent_harness.agent.event_log.backends.file_backend::FileEventLogBackend (POS: per-session jsonl event log that keeps the full prompts and tool results of every turn)
- myrm_agent_harness.runtime.context.offload::remove_session_context (POS: Context offload: persist full tool outputs and conversation snapshots to persistent volume.)
- myrm_agent_harness.runtime.context.session.session_continuity::clear_checkpoint_threads (POS: framework-neutral SSOT dropping a chat's LangGraph checkpoint threads)
- myrm_agent_harness.agent.security.approval_flow::get_allowlist, reset_denial_counter (POS: session-scoped approval grants and the cross-turn denial circuit breaker)
- myrm_agent_harness.api.hooks::get_background_registry (POS: the shell jobs a chat's runs started, keyed by the chat's session key)
- app.config.settings::get_settings (POS: location of the event log directory)
- app.services.agent.execution_cache::close_execution_cache_for_chat_all_agents (POS: per-chat agent execution scopes)
- app.services.agent.params.workspace_resolve::chat_session_id (POS: the key a web chat's runs record their approvals, denials and background jobs under)
- app.services.agent.streaming_support.stream_collector::release_parked_hitl (POS: Agent API persistence helper. Converts transient SSE events into durable Message.extra_data metadata, and holds the registry of each chat's parked run)
- app.services.external_agents.runtime_pool_registry::close_external_agent_pool_for_chat (POS: per-chat external agent runtimes)
- app.services.agent.adaptive_wakeup::get_adaptive_wakeup_service (POS: the wake budget and stop flag kept in memory per chat)
- app.core.memory::get_cascade_memory_manager (POS: memory store used for deletion cascades)
- app.services.infra.sandbox_cleanup::cleanup_chat_workspaces (POS: storage workspace and artifact vault cleanup, one vault scan per batch)
- app.services.workspace.session_worktree.remove::dispose_chat_worktrees (POS: removes the git worktrees a chat worked in, saving their changes on a branch first)
- app.services.chat.chat_todo_sync::chat_list_folder, seed_todos_in_workspace (POS: the chat's list, written back into a sandbox a recycle emptied)
- app.database.repositories.chat_repo::ChatRepository, app.database.repositories.uow::UnitOfWork (POS: the chats that still work in a sandbox)

[OUTPUT]
- clear_conversation_state: checkpoint threads, session grants and the denial counter of a chat, and the card its parked run waits at
- reset_external_agent_sessions: the in-memory conversation of a chat's external agents
- clear_runtime_caches: the card its parked run waits at, running pools, execution scopes, background shell jobs, ephemeral session deltas, wake budget and stop flag of a chat
- remove_chat_event_log: the event log file of a chat
- clear_extract_retry_queue: pending memory-extraction retries of a chat
- forget_chat_memories: memories derived from a chat plus its retry queue
- remove_chat_files: storage workspaces and artifact vault objects of one or many chats, plus what remove_session_context removes of each: its access records and, when its id is its own directory key, its directory (branch bookmarks, pins); nothing for the shared names system and default; a sandbox a surviving chat still works in gets that chat's list back
- remove_chat_worktrees: the git worktrees of one or many chats, their changes saved on a branch first
- dispose_permanently_deleted_chats: all of the above, in the order a permanent delete needs

[POS]
Single definition of the per-chat teardown steps. Permanent delete, empty trash and the trash and incognito
auto-purges run all of them through ``dispose_permanently_deleted_chats``; focus flush, soft delete and the
safe vault purge compose only the steps that apply to them (the purge keeps stored memories by design).
The database rows are deleted first and are the source of truth; each step is fail-open because a leftover
is logged and recoverable while an exception would abort a deletion that already committed.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Sequence
from pathlib import Path

from myrm_agent_harness.agent.event_log.backends.file_backend import FileEventLogBackend
from myrm_agent_harness.agent.security.approval_flow import get_allowlist, reset_denial_counter
from myrm_agent_harness.runtime.context.offload import remove_session_context
from myrm_agent_harness.runtime.context.session.session_continuity import clear_checkpoint_threads

from app.config.settings import get_settings
from app.database.repositories.chat_repo import ChatRepository
from app.database.repositories.uow import UnitOfWork
from app.services.agent.execution_cache import close_execution_cache_for_chat_all_agents
from app.services.agent.params.workspace_resolve import chat_session_id, default_chat_workspace_path
from app.services.agent.streaming_support.stream_collector import release_parked_hitl
from app.services.chat.chat_todo_sync import chat_list_folder, seed_todos_in_workspace
from app.services.external_agents.runtime_pool_registry import close_external_agent_pool_for_chat

logger = logging.getLogger(__name__)

_GRANT_OWNER = "sandbox"


async def clear_conversation_state(chat_id: str) -> bool:
    """Drop the LangGraph checkpoint threads and the session-scoped approvals of a chat, and retire its parked card.

    The card a parked run waits at belongs to a checkpoint thread this step deletes, so it is retired first: its timer
    would otherwise resume a conversation that no longer exists. Checkpoints are derived state (every turn rebuilds the
    history from the database), so a failure is reported through the return value instead of raised. Session grants and
    the denial counter are cleared even when the checkpoint is not, so no privilege outlives the conversation; the runs
    of a web chat record both under the session key of the chat, not under its id.

    Returns:
        True when every checkpoint thread alias of the chat is gone.
    """
    release_parked_hitl(chat_id)
    checkpoint_cleared = False
    try:
        from app.platform_utils import get_checkpointer

        await clear_checkpoint_threads(get_checkpointer(), chat_id)
        checkpoint_cleared = True
    except Exception as exc:
        logger.warning("Failed to clear LangGraph checkpoint threads (chat=%s): %s", chat_id, exc)

    try:
        approval_key = chat_session_id(chat_id)
        await get_allowlist().clear_session(_GRANT_OWNER, approval_key)
        reset_denial_counter(approval_key)
    except Exception as exc:
        logger.warning("Failed to clear session allowlist/denial state (chat=%s): %s", chat_id, exc)
    return checkpoint_cleared


async def reset_external_agent_sessions(chat_id: str) -> None:
    """Make the external agents of a chat forget the conversation without touching its other runtimes.

    Stopping the chat's external agent pool drops every in-memory session id a CLI backend would resume and
    ends resident ACP sessions. The persisted session ids live on the chat row and are reset in the
    transaction that flushes the messages, so no later turn resumes the flushed conversation.
    """
    await close_external_agent_pool_for_chat(chat_id)


async def clear_runtime_caches(chat_id: str) -> None:
    """Stop what is still running for a chat and evict its in-memory state, including the card its parked run waits at."""
    from app.services.agent.adaptive_wakeup import get_adaptive_wakeup_service

    release_parked_hitl(chat_id)
    await close_external_agent_pool_for_chat(chat_id)
    await close_execution_cache_for_chat_all_agents(chat_id)
    await _end_background_jobs(chat_id)
    # The delta store deletes its SQLite rows synchronously and waits up to 30 s for the write lock. A coroutine that
    # holds the lock can only release it when the loop runs, so the wait must not happen on the loop thread.
    await asyncio.to_thread(_clear_ephemeral_deltas, chat_id)
    get_adaptive_wakeup_service().forget_chat(chat_id)


async def _end_background_jobs(chat_id: str) -> None:
    """End the shell jobs a chat's runs started: a deleted chat has nowhere to report their results to.

    A Stop leaves them running on purpose, so deleting the chat is the one thing that ends them. They are keyed by the
    session key of the chat, not by its id. Fail-open like every teardown step: a job left running is logged.
    """
    try:
        from myrm_agent_harness.api.hooks import get_background_registry

        ended = await get_background_registry().kill_session_jobs(chat_session_id(chat_id))
        if ended:
            logger.info("Ended %d background job(s) of a deleted chat (chat=%s)", ended, chat_id)
    except Exception as exc:
        logger.warning("Failed to end the background jobs (chat=%s): %s", chat_id, exc)


async def remove_chat_event_log(chat_id: str) -> None:
    """Delete the event log of a chat, which keeps the full prompts and tool results of every turn.

    Fail-open: the log is also swept by age, so a leftover is logged instead of aborting the deletion.
    """
    try:
        backend = FileEventLogBackend(log_dir=Path(get_settings().database.event_log_dir), session_id=chat_id)
        if await backend.remove_session_log(chat_id):
            logger.debug("Removed event log (chat=%s)", chat_id)
    except Exception as exc:
        logger.warning("Failed to remove event log (chat=%s): %s", chat_id, exc)


async def clear_extract_retry_queue(chat_id: str) -> None:
    """Drop pending memory-extract retry work of a chat."""
    try:
        from app.services.memory.extract_retry.extract_retry_queue import clear_for_chat

        await clear_for_chat(chat_id)
    except Exception as exc:
        logger.warning("Failed to clear memory extract retry queue (chat=%s): %s", chat_id, exc)


async def forget_chat_memories(chat_id: str) -> None:
    """Cascade-delete the memories derived from a chat (Right to be Forgotten) and its retry queue."""
    try:
        from app.core.memory import get_cascade_memory_manager

        manager = await get_cascade_memory_manager()
        counts = await manager.purge_by_source_chat_id(chat_id)
        if any(counts.values()):
            logger.info("Cascade deleted memories for chat=%s: %s", chat_id, counts)
    except Exception as exc:
        logger.warning("Cascade memory deletion failed (chat=%s): %s", chat_id, exc)
    await clear_extract_retry_queue(chat_id)


def _sandbox_folders_on_disk(chat_ids: Sequence[str]) -> list[str]:
    """The JIT sandboxes of the given chats that exist now: the folders the workspace cleanup is about to recycle."""
    folders: list[str] = []
    for chat_id in chat_ids:
        try:
            folder = str(default_chat_workspace_path(chat_id))
        except ValueError:
            continue
        if os.path.isdir(folder):
            folders.append(folder)
    return folders


def _missing_folders(folders: Sequence[str]) -> set[str]:
    return {folder for folder in folders if not os.path.isdir(folder)}


async def _realign_recycled_sandboxes(sandboxes: Sequence[str], removed_chat_ids: Sequence[str]) -> None:
    """Write the list back into the recycled sandboxes that surviving chats still work in.

    A fork works in its parent's sandbox until it gets copies of its own, so recycling the parent's sandbox empties the
    fork's folder as well, and the list the fork shows goes with it. The list is written from the plan the fork's branch
    holds. Fail-open, like every teardown step.
    """
    recycled = await asyncio.to_thread(_missing_folders, sandboxes)
    if not recycled:
        return
    try:
        async with UnitOfWork() as uow:
            session = uow.session
            assert session is not None
            sharers = await ChatRepository.get_chat_ids_by_workspace_dirs(session, list(recycled))
        removed = set(removed_chat_ids)
        for chat_id in sharers:
            if chat_id not in removed and await chat_list_folder(chat_id) in recycled:
                await seed_todos_in_workspace(chat_id)
    except Exception as exc:
        logger.warning("Failed to write the lists back into recycled sandboxes: %s", exc)


async def remove_chat_files(chat_ids: Sequence[str]) -> None:
    """Remove the storage workspaces, artifact vault objects and context-root leftovers of the given chats.

    Workspaces and vault objects go in one batch: every vault scan reads all object metadata, so N chats cost N scans.
    The branch bookmarks, pins and access records live in the shared context root, outside the workspace, so removing
    the workspace leaves them behind; ``remove_session_context`` decides which of them go with which id. A sandbox that
    a surviving chat still works in gets its list back afterwards. Fail-open, like every teardown step: a leftover is
    logged and keeps neither the next chat nor the next step from running.
    """
    try:
        sandboxes = await asyncio.to_thread(_sandbox_folders_on_disk, chat_ids)
    except Exception as exc:
        logger.warning("Failed to list the sandboxes of the chats being removed: %s", exc)
        sandboxes = []
    try:
        from app.services.infra.sandbox_cleanup import cleanup_chat_workspaces

        results = await cleanup_chat_workspaces(list(chat_ids))
        logger.debug("Chat workspaces cleaned (chats=%d): %s", len(chat_ids), results)
    except Exception as exc:
        logger.error("Chat workspace cleanup failed (chats=%d): %s", len(chat_ids), exc)

    for chat_id in chat_ids:
        try:
            await remove_session_context(chat_id)
        except Exception as exc:
            logger.warning("Failed to remove the context directory (chat=%s): %s", chat_id, exc)
    await _realign_recycled_sandboxes(sandboxes, chat_ids)


async def remove_chat_worktrees(chat_ids: Sequence[str]) -> None:
    """Remove the git worktrees the given chats worked in, after saving what each changed on its branch.

    Fail-open, like every teardown step: a worktree that could not be saved or removed is logged and kept, and the next
    start's sweep tries it again.
    """
    try:
        from app.services.workspace.session_worktree.remove import dispose_chat_worktrees

        await dispose_chat_worktrees(chat_ids)
    except Exception as exc:
        logger.error("Session worktree cleanup failed (chats=%d): %s", len(chat_ids), exc)


async def dispose_permanently_deleted_chats(chat_ids: Sequence[str]) -> None:
    """Tear down everything the permanently deleted chats left behind.

    Producers are stopped first so nothing re-writes state while it is erased.
    """
    for chat_id in chat_ids:
        await clear_runtime_caches(chat_id)
        await remove_chat_event_log(chat_id)
        await clear_conversation_state(chat_id)
        await forget_chat_memories(chat_id)
    await remove_chat_worktrees(chat_ids)
    await remove_chat_files(chat_ids)


def _clear_ephemeral_deltas(chat_id: str) -> None:
    try:
        from myrm_agent_harness.toolkits.memory.ephemeral_delta.notify import (
            clear_ephemeral_deltas_for_session,
        )

        clear_ephemeral_deltas_for_session(chat_id)
    except Exception as exc:
        logger.warning("Failed to clear ephemeral session deltas (chat=%s): %s", chat_id, exc)
