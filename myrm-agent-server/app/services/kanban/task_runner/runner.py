"""Kanban TaskRunner — bridges KanbanTask to the Agent execution pipeline.

Implements the ``TaskRunner`` protocol from the harness layer, wiring each
task through ``AgentProfileResolver`` → ``AgentFactory`` → ``GeneralAgent``
so that WorkBoard tasks execute with the full agent profile (model, skills,
tools, memory, security).

[INPUT]
- myrm_agent_harness.toolkits.kanban.protocols::TaskRunner (POS: Harness protocol.)
- myrm_agent_harness.toolkits.kanban.context_builder::build_task_context (POS: Worker context.)
- myrm_agent_harness.toolkits.kanban.types::KanbanTask, TaskTimeoutError (POS: Kanban domain types.)
- myrm_agent_harness.agent.goals.protocols::GoalProvider (POS: Goal lifecycle protocol.)
- myrm_agent_harness.api.hooks::deferral_wait_s (POS: Waitable provider usage-limit window of an LLM error.)
- app.services.agent.goals.goal_registry::GoalRegistry (POS: Registry of the goal providers of running turns; a goal-mode run registers its provider and gives it back.)
- task_runner.stream::build_multimodal_query, _StreamAccumulator (POS: Multimodal query assembly; the accumulator of a run's stream, which tells whether it stopped for an approval.)
- task_runner.worktree::resolve_workspace, resolve_extra_workspaces, cleanup_worktree, merge_task_worktree, hold_for_unlanded_parents, hold_for_unusable_workdir (POS: Git worktree isolation across the task's repositories and the run-entry gates on parents' failed merges and on a too-broad working folder.)
- task_runner.profile::resolve_agent_profile (POS: Agent profile resolution.)
- task_runner.agent_run::execute_agent (POS: Worker agent build and stream draining for one task.)
- task_runner.background::register_background_tokens, unregister_background_tokens (POS: The control tokens a persistent background task's run is stopped and steered with.)
- task_runner.outcomes::map_goal_outcome, resolve_run_outcome (POS: What a finished run means for its task.)
- task_runner.external::run_on_external_agent (POS: The run of a task that names an external agent, in place of the worker agent.)
- task_runner.wait_note::wait_note (POS: The line a task shows while it waits for a shared working folder.)

[OUTPUT]
- KanbanTaskRunner: Concrete TaskRunner with goal-mode support, per-workspace
  write serialization and ``SCHEDULED`` rescheduling of provider usage limits.

[POS]
Server-layer TaskRunner that executes kanban tasks through the agent pipeline.
``agent_run`` builds and streams the agent and ``outcomes`` decides what the
finished run means (completion gate, goal-mode mapping); this module schedules
the run, reschedules provider usage limits and serializes agent writes to shared
workspace directories to prevent concurrent file corruption. Supports goal-mode
for autonomous multi-turn execution via GoalProvider injection.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from myrm_agent_harness.api import KanbanStore
from myrm_agent_harness.api.hooks import deferral_wait_s

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from myrm_agent_harness.agent.goals.protocols import GoalProvider
from myrm_agent_harness.toolkits.kanban.context_builder import build_task_context
from myrm_agent_harness.toolkits.kanban.types import (
    BlockKind,
    KanbanTask,
    TaskExecutionResult,
    TaskTimeoutError,
)

from app.core.agent.run_activity import track_background_agent_run
from app.core.channel_bridge.persistent_background import is_persistent_background
from app.services.agent.goals.goal_registry import GoalRegistry
from app.services.kanban.task_runner.agent_run import execute_agent
from app.services.kanban.task_runner.background import register_background_tokens, unregister_background_tokens
from app.services.kanban.task_runner.external import run_on_external_agent
from app.services.kanban.task_runner.outcomes import map_goal_outcome, resolve_run_outcome
from app.services.kanban.task_runner.profile import (
    _ResolvedProfile,
    resolve_agent_profile,
)
from app.services.kanban.task_runner.stream import (
    _classify_content_type,
    _StreamAccumulator,
    build_multimodal_query,
)
from app.services.kanban.task_runner.wait_note import wait_note
from app.services.kanban.task_runner.worktree import (
    cleanup_worktree,
    hold_for_unlanded_parents,
    hold_for_unusable_workdir,
    merge_task_worktree,
    resolve_extra_workspaces,
    resolve_workspace,
)

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_SECONDS = 600
_BACKGROUND_TASK_TIMEOUT_SECONDS = 3600
# Far above the worker's: a turn on an external agent is a whole coding session, and the time a person takes to answer
# one of its requests passes inside it.
_EXTERNAL_TASK_TIMEOUT_SECONDS = 4 * 3600
_USAGE_LIMIT_BLOCK_REASON = "Waiting for the model usage limit to reset; resumes automatically"

__all__ = ["KanbanTaskRunner", "_ResolvedProfile", "_classify_content_type"]


class KanbanTaskRunner:
    """Concrete TaskRunner that executes tasks through the Agent pipeline."""

    def __init__(
        self,
        store: KanbanStore,
        *,
        timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._store = store
        self._timeout_seconds = timeout_seconds
        self._workspace_locks: dict[str, asyncio.Lock] = {}

    async def run(self, task: KanbanTask) -> tuple[bool, str] | TaskExecutionResult:
        # Before anything is built or paid for: a working folder the workspace gate would refuse, or a parent whose
        # code never landed, holds the task for the user.
        if (held := await hold_for_unusable_workdir(self._store, task)) is not None:
            return held
        if (held := await hold_for_unlanded_parents(self._store, task)) is not None:
            return held
        context = await build_task_context(self._store, task.task_id)
        profile = await resolve_agent_profile(task.agent_id)
        workspace_root = await resolve_workspace(self._store, task)
        extra_roots = await resolve_extra_workspaces(self._store, task)
        context = self._augment_context(task, context, workspace_root, extra_roots)
        query_input = await build_multimodal_query(task, context)

        is_background_task = is_persistent_background(task.metadata)
        default_timeout = _BACKGROUND_TASK_TIMEOUT_SECONDS if is_background_task else self._timeout_seconds
        if task.external_agent:
            default_timeout = _EXTERNAL_TASK_TIMEOUT_SECONDS
        effective_timeout = task.max_runtime_seconds or default_timeout

        goal_provider = await self._setup_goal_provider(task) if task.goal_mode else None

        register_background_tokens(task)
        t0 = time.monotonic()
        acc = _StreamAccumulator()
        async with self._workspaces_lock(task, (workspace_root, *extra_roots)):
            try:
                with track_background_agent_run():
                    if task.external_agent:
                        # The agent has no ``kanban_complete`` to call: its closing words are the result, so neither the
                        # goal mapping nor the completion gate below applies.
                        return await asyncio.wait_for(
                            run_on_external_agent(
                                self._store, task, query_input, workspace_root=workspace_root, extra_roots=extra_roots
                            ),
                            timeout=effective_timeout,
                        )
                    result = await asyncio.wait_for(
                        self._execute_agent(
                            task,
                            query_input,
                            profile,
                            workspace_root,
                            extra_roots=extra_roots,
                            goal_provider=goal_provider,
                            acc=acc,
                        ),
                        timeout=effective_timeout,
                    )
                outcome = await self._map_goal_outcome(task, goal_provider, result) if goal_provider else result
                return await self._resolve_run_outcome(task.task_id, outcome, request_reason=acc.unanswered_request_reason)
            except asyncio.TimeoutError:
                elapsed = time.monotonic() - t0
                logger.warning(
                    "Kanban task %s timed out after %.0fs (limit %ds)",
                    task.task_id[:8],
                    elapsed,
                    effective_timeout,
                )
                raise TaskTimeoutError(
                    task_id=task.task_id,
                    elapsed_seconds=elapsed,
                    limit_seconds=effective_timeout,
                ) from None
            except Exception as exc:
                wait_s = deferral_wait_s(exc)
                if wait_s is not None:
                    logger.warning(
                        "Kanban task %s hit a provider usage limit; rescheduled in %.0fs: %s",
                        task.task_id[:8],
                        wait_s,
                        exc,
                    )
                    return TaskExecutionResult.blocked(
                        _USAGE_LIMIT_BLOCK_REASON,
                        block_kind=BlockKind.SCHEDULED,
                        scheduled_until=datetime.now(UTC) + timedelta(seconds=wait_s),
                    )
                logger.warning("Kanban task %s failed: %s", task.task_id[:8], exc)
                return False, str(exc)
            finally:
                unregister_background_tokens(task)
                if goal_provider:
                    GoalRegistry.unregister(f"kanban:{task.task_id}", goal_provider)

    @staticmethod
    def _augment_context(
        task: KanbanTask,
        context: str,
        workspace_root: str | None,
        extra_roots: Sequence[str] = (),
    ) -> str:
        """Append execution-environment hints to the worker context.

        Every kanban agent learns its workspace root, and the folders of the task's further repositories;
        business layers can additionally inject task-specific instructions through the
        ``context_annotations`` metadata key (a list of strings).
        """
        additions: list[str] = []
        if workspace_root:
            additions.append(f"Workspace root: {workspace_root}")
        if extra_roots:
            additions.append(f"Further repositories of this task (work in them as well): {', '.join(extra_roots)}")
        annotations = task.metadata.get("context_annotations") if task.metadata else None
        if isinstance(annotations, list):
            additions.extend(str(item) for item in annotations if item)
        if not additions:
            return context
        return f"{context}\n\n## Execution environment\n" + "\n".join(additions)

    @asynccontextmanager
    async def _workspaces_lock(self, task: KanbanTask, roots: Sequence[str | None]) -> AsyncIterator[None]:
        """Hold the lock of every folder of ``roots``.

        The folders are taken in one fixed order, so two tasks sharing several of them cannot each hold one and wait
        for the other's.
        """
        async with AsyncExitStack() as stack:
            for key in sorted({os.path.realpath(root) for root in roots if root}):
                await stack.enter_async_context(self._workspace_lock(task, key))
            yield

    @asynccontextmanager
    async def _workspace_lock(
        self,
        task: KanbanTask,
        workspace_root: str | None,
    ) -> AsyncIterator[None]:
        """Serialize agent writes to a shared workspace directory.

        Tasks without a resolved workspace (``None``) skip locking entirely, as
        there is no shared directory to corrupt. Worktree-backed tasks already
        resolve to per-task unique paths, so they never contend here.
        """
        if not workspace_root:
            yield
            return
        key = os.path.realpath(workspace_root)
        lock = self._workspace_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._workspace_locks[key] = lock

        if lock.locked():
            note = await wait_note()
            try:
                await self._store.update_heartbeat(task.task_id, note=note)
            except Exception:
                logger.debug("Could not write wait note for %s", task.task_id[:8])

        await lock.acquire()
        try:
            yield
        finally:
            lock.release()
            if not lock.locked():
                self._workspace_locks.pop(key, None)

    async def cleanup_worktree(self, task: KanbanTask) -> bool:
        return await cleanup_worktree(self._store, task)

    async def merge_task_worktree(self, task: KanbanTask) -> tuple[bool, list[str]]:
        return await merge_task_worktree(self._store, task)

    async def _load_attachment_ids(self, task_id: str) -> list[str]:
        from app.services.kanban.task_runner.stream import (
            _load_attachment_ids as load_ids,
        )

        return await load_ids(task_id)

    async def _extract_pdf_text(self, file_id: str) -> str:
        from app.services.kanban.task_runner.stream import (
            _extract_pdf_text as extract_pdf,
        )

        return await extract_pdf(file_id)

    async def _extract_document_text(self, file_id: str) -> str:
        from app.services.kanban.task_runner.stream import (
            _extract_document_text as extract_doc,
        )

        return await extract_doc(file_id)

    async def _build_multimodal_query(
        self,
        task: KanbanTask,
        text_context: str,
    ) -> str | list[dict[str, object]]:
        return await build_multimodal_query(
            task,
            text_context,
            load_attachment_ids=self._load_attachment_ids,
            extract_pdf=self._extract_pdf_text,
            extract_document=self._extract_document_text,
        )

    async def _setup_goal_provider(self, task: KanbanTask) -> GoalProvider:
        """Register the GoalProvider of a goal-mode kanban task's run, creating or resuming the task's goal."""
        from myrm_agent_harness.agent.goals.types import GoalBudget, GoalStatus

        session_id = f"kanban:{task.task_id}"
        provider = GoalRegistry.register(session_id)

        active = await provider.get_active_goal(session_id)
        if active:
            return provider

        latest = await provider.get_latest_goal(session_id)
        if latest and not latest.is_terminal and latest.status in (GoalStatus.PAUSED, GoalStatus.BUDGET_LIMITED, GoalStatus.WAIT):
            await provider.resume_goal(latest.goal_id, reset_turns=False)
            logger.info("Goal %s resumed for kanban task %s", latest.goal_id, task.task_id[:8])
            return provider

        budget = GoalBudget(max_turns=task.goal_max_turns or 10)
        criteria = task.metadata.get("completion_criteria")
        acceptance: list[dict[str, object]] | None = None
        if isinstance(criteria, list):
            acceptance = criteria
        elif isinstance(criteria, str) and criteria.strip():
            acceptance = [{"type": "semantic", "criteria": criteria}]

        await provider.create_goal(
            session_id=session_id,
            objective=task.description or task.title,
            budget=budget,
            acceptance_criteria=acceptance,
            ui_summary=task.title[:120],
        )
        logger.info(
            "Goal created for kanban task %s (max_turns=%s)",
            task.task_id[:8],
            budget.max_turns,
        )
        return provider

    async def _map_goal_outcome(
        self,
        task: KanbanTask,
        goal_provider: GoalProvider,
        agent_result: tuple[bool, str],
    ) -> tuple[bool, str] | TaskExecutionResult:
        return await map_goal_outcome(self._store, task, goal_provider, agent_result)

    async def _resolve_run_outcome(
        self,
        task_id: str,
        agent_result: tuple[bool, str] | TaskExecutionResult,
        *,
        request_reason: str | None = None,
    ) -> tuple[bool, str] | TaskExecutionResult:
        return await resolve_run_outcome(self._store, task_id, agent_result, request_reason=request_reason)

    async def _execute_agent(
        self,
        task: KanbanTask,
        context: str | list[dict[str, object]],
        profile: _ResolvedProfile | None,
        workspace_root: str | None = None,
        goal_provider: GoalProvider | None = None,
        *,
        extra_roots: Sequence[str] = (),
        acc: _StreamAccumulator,
    ) -> tuple[bool, str]:
        return await execute_agent(
            self._store,
            task,
            context,
            profile,
            workspace_root=workspace_root,
            extra_roots=extra_roots,
            goal_provider=goal_provider,
            acc=acc,
        )
