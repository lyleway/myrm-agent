"""Subagent cancel, steer, list, and wait operations.

[INPUT]
- manager::SubagentManager (POS: Access to internal state via self reference)
- types::SubAgentStatus, CancellationStrategy, CouncilResult, SubagentConfig
- agent.base_agent::BaseAgent (POS: Agent base class that owns a SubagentManager instance)
- notifications::NotificationManager (POS: Push-based notification formatting for subagent completion events and active subagent context injection.)
- utils.runtime.steering::SteeringToken (POS: Steering token mechanism. Allows external message injection during Agent runtime to interrupt the current tool chain.)

[OUTPUT]
- SubagentControlMixin: Mixin providing cancel_child, cancel_all, steer_child,
  list_children, has_running_children, keep_while_descendants_run, wait_children, drain_notifications,
  run_alternatives, run_chain, run_council, run_with_verification

[POS]
Control plane operations for SubagentManager.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from functools import cached_property
from typing import TYPE_CHECKING, cast

from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.sub_agents.types import (
    CancellationStrategy,
    CouncilResult,
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)

if TYPE_CHECKING:
    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.agent.sub_agents.manager import SubagentManager, SubagentTask
    from myrm_agent_harness.agent.sub_agents.notifications import NotificationManager
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
    from myrm_agent_harness.utils.runtime.steering import SteeringToken

logger = logging.getLogger(__name__)


class SubagentControlMixin:
    """Cancel, steer, list, wait, chain, council, verify, and drain operations for SubagentManager."""

    _children: dict[str, SubagentTask]
    _children_types: dict[str, str]
    _children_descriptions: dict[str, str]
    _children_configs: dict[str, SubagentConfig]
    _children_results: dict[str, SubAgentResult]
    _children_steering: dict[str, SteeringToken]
    _children_internal: dict[str, bool]
    _cancel_flags: dict[str, bool]
    _graceful_cancel_timeouts: dict[str, asyncio.Task[None]]
    _background_tasks: set[asyncio.Task[object]]
    _children_agents: dict[str, BaseAgent]
    _children_observability: dict[str, dict[str, object]]
    _children_detached: dict[str, bool]
    _notification_manager: NotificationManager

    def _as_manager(self) -> SubagentManager:
        """This mixin only exists inside ``SubagentManager``; the orchestrators take the whole manager."""
        return cast("SubagentManager", self)

    def list_children(self) -> list[dict[str, object]]:
        children: list[dict[str, object]] = []

        for task_id, task in self._children.items():
            if self._children_internal.get(task_id, False):
                continue
            metadata = self._child_observability_metadata(task_id)  # type: ignore[attr-defined]
            # Cancel 请求已发出（IMMEDIATE task.cancel / GRACEFUL+CHECKPOINT flag）
            # 但 task 尚未 done 时仍留在 _children；此时应如实报告 cancelled，
            # 否则 SSE/REST 会持续向客户端广播 running，覆盖已取消的前端状态。
            cancelled_requested = self._cancel_flags.get(task_id, False) or task.cancelled()
            children.append(
                {
                    "task_id": task_id,
                    "agent_type": self._children_types.get(task_id, "unknown"),
                    "description": self._children_descriptions.get(task_id, ""),
                    "status": (SubAgentStatus.CANCELLED.value if cancelled_requested else SubAgentStatus.RUNNING.value),
                    "done": task.done(),
                    "cancelled": task.cancelled(),
                    **metadata,
                }
            )

        for task_id, result in self._children_results.items():
            if result.internal or self._children_internal.get(task_id, False):
                continue
            children.append(
                {
                    **result.to_dict(),
                    **self._child_observability_metadata(task_id),  # type: ignore[attr-defined]
                }
            )

        return children

    @cached_property
    def _lingering_agents(self) -> dict[str, BaseAgent]:
        """Children that ended normally while their own detached children still run, until those end."""
        return {}

    def keep_while_descendants_run(self, task_id: str, agent: BaseAgent) -> None:
        """Hold an ended child whose own detached children still run: they sit in its manager, which nothing else reaches."""
        self._drop_ended_lingering_agents()
        if agent.has_running_children():
            self._lingering_agents[task_id] = agent

    def _drop_ended_lingering_agents(self) -> None:
        for task_id, agent in list(self._lingering_agents.items()):
            if not agent.has_running_children():
                del self._lingering_agents[task_id]

    def has_running_children(self) -> bool:
        """Whether any child still executes: detached and verifier children count, so does one winding down after a cancel.

        A child that ended while its own detached children still run counts until they end. A host that is about to
        close what this agent runs on (its executor and its shell) asks first, because a child's running step ends with
        it, whatever the depth it runs at.
        """
        if any(not task.done() for task in self._children.values()):
            return True
        self._drop_ended_lingering_agents()
        return bool(self._lingering_agents)

    def patch_child_running_token_usage(self, task_id: str, token_usage: dict[str, object]) -> None:
        """Update running-child observability with cumulative token usage (REST + list)."""
        if task_id not in self._children_observability:
            return
        snapshot = dict(self._children_observability[task_id])
        snapshot["token_usage"] = token_usage
        self._children_observability[task_id] = snapshot

    async def _graceful_cancel_timeout_handler(self, task_id: str, task: SubagentTask, timeout_seconds: float) -> None:
        """Force-cancel if graceful cancellation exceeds timeout."""
        try:
            await asyncio.sleep(timeout_seconds)
            if not task.done():
                logger.warning(
                    "[subagent:%s] Graceful cancellation timeout (%.0fs), forcing immediate cancellation",
                    task_id,
                    timeout_seconds,
                )
                task.cancel()
        except asyncio.CancelledError:
            pass

    def cancel_child(self, task_id: str) -> bool:
        task = self._children.get(task_id)
        if task is None:
            logger.warning("Cannot cancel task %s: not found in running tasks", task_id)
            return False
        if task.done():
            logger.warning("Cannot cancel task %s: already done", task_id)
            return False

        config = self._children_configs.get(task_id)
        if config is None:
            task.cancel()
            logger.info("[subagent:%s] Cancelled (no config, using IMMEDIATE)", task_id)
            return True

        strategy = config.cancellation_strategy

        if strategy == CancellationStrategy.IMMEDIATE:
            task.cancel()
            self._cancel_flags[task_id] = True
            logger.info("[subagent:%s] Cancelled (IMMEDIATE)", task_id)
        elif strategy == CancellationStrategy.GRACEFUL:
            self._cancel_flags[task_id] = True
            logger.info("[subagent:%s] Cancel flag set (GRACEFUL)", task_id)
            timeout_task = asyncio.create_task(
                self._graceful_cancel_timeout_handler(task_id, task, config.graceful_cancel_timeout_seconds)
            )
            self._graceful_cancel_timeouts[task_id] = timeout_task
        elif strategy == CancellationStrategy.CHECKPOINT:
            try:
                checkpoint = self._checkpoint_manager.create_checkpoint(  # type: ignore[attr-defined]
                    task_id,
                    self._children_agents,
                    self._children_configs,
                    self._children_types,
                    self._parent_agent,  # type: ignore[attr-defined]
                )
                save_task = asyncio.create_task(self._checkpoint_storage.save(checkpoint))  # type: ignore[attr-defined]
                self._background_tasks.add(save_task)
                save_task.add_done_callback(self._background_tasks.discard)
                logger.info(
                    "[subagent:%s] Checkpoint scheduled (progress=%.1f%%)",
                    task_id,
                    checkpoint.progress * 100,
                )
            except Exception as e:
                logger.error("[subagent:%s] Failed to create checkpoint: %s", task_id, e)

            self._cancel_flags[task_id] = True
            logger.info("[subagent:%s] Cancel flag set (CHECKPOINT)", task_id)
            timeout_task = asyncio.create_task(
                self._graceful_cancel_timeout_handler(task_id, task, config.graceful_cancel_timeout_seconds)
            )
            self._graceful_cancel_timeouts[task_id] = timeout_task

        return True

    def cancel_all(self, include_detached: bool = True) -> int:
        """Cancel running children using each child's configured strategy.

        ``include_detached=False`` skips children spawned with ``wait=False``
        (background/detached) so a parent run ending normally does not kill them.
        Explicit user cancel (cancel-all / cancel-child / cascade) always passes
        ``True`` and cancels every running child, and the detached children of children that already ended.
        """
        cancelled = 0
        for task_id, task in list(self._children.items()):
            if task.done():
                continue
            if not include_detached and self._children_detached.get(task_id, False):
                continue
            if self.cancel_child(task_id):
                cancelled += 1
                logger.info("[subagent:%s] Cancel requested (parent propagation)", task_id)
        if include_detached:
            # A child that ended normally left its own detached children running; only a stop ends them.
            cancelled += sum(agent.cancel_all_children() for agent in list(self._lingering_agents.values()))
        return cancelled

    def steer_child(
        self,
        task_id: str,
        message: str,
        config_overlay: dict[str, object] | None = None,
    ) -> bool:
        """Inject a steering message and optional Continual config overlay into a running child agent.

        Returns False when the child cannot take the message (unknown, finished, or already closing its run).
        """
        st = self._children_steering.get(task_id)
        if st is None:
            task = self._children.get(task_id)
            if task is None:
                logger.warning("Cannot steer task %s: not found", task_id)
                return False
            logger.warning("Cannot steer task %s: no steering token (already completed?)", task_id)
            return False
        if not st.steer(message):
            logger.warning("Cannot steer task %s: its run has ended", task_id)
            return False
        logger.info("[subagent:%s] Steering message queued (%d chars)", task_id, len(message))

        if config_overlay:
            cfg = self._children_configs.get(task_id)
            if cfg is not None:
                for k, v in config_overlay.items():
                    if hasattr(cfg, k):
                        try:
                            setattr(cfg, k, v)
                            logger.info("[subagent:%s] Applied Continual config overlay: %s=%s", task_id, k, v)
                        except Exception as e:
                            logger.warning("[subagent:%s] Failed to overlay config attr %s: %s", task_id, k, e)
        return True

    async def wait_children(
        self,
        task_ids: list[str],
        min_success_rate: float = 0.5,
        timeout: float | None = None,
    ) -> dict[str, object]:
        """Wait for multiple child tasks to complete and aggregate results."""
        from .orchestrator import wait_children

        return await wait_children(self._as_manager(), task_ids, min_success_rate, timeout)

    async def run_alternatives(
        self,
        task_description: str,
        configs: list[tuple[str, SubagentConfig]],
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        cancel_token: CancellationToken | None = None,
    ) -> list[SubAgentResult]:
        """Spawn N subagents in parallel for the same task; return all results without auto-merging."""
        from .orchestrator import run_alternatives

        return await run_alternatives(
            self._as_manager(),
            task_description,
            configs,
            context,
            tool_registry_getter,
            cancel_token=cancel_token,
        )

    async def run_chain(
        self,
        configs: list[tuple[str, SubagentConfig, str]],
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        cancel_token: CancellationToken | None = None,
    ) -> SubAgentResult:
        """Execute subagents in chain: A -> B -> C, each receiving previous result."""
        from .orchestrator import run_chain

        return await run_chain(self._as_manager(), configs, context, tool_registry_getter, cancel_token=cancel_token)

    async def run_council(
        self,
        task_description: str,
        expert_configs: list[tuple[str, SubagentConfig]],
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        *,
        chair_config: SubagentConfig | None = None,
        cross_review_rounds: int = 1,
        cross_review_prompt_template: str = "",
        chair_prompt_template: str = "",
        cancel_token: CancellationToken | None = None,
    ) -> CouncilResult:
        """Run a multi-expert council session with cross-review and chair synthesis."""
        from .orchestrator import run_council

        return await run_council(
            self._as_manager(),
            task_description=task_description,
            expert_configs=expert_configs,
            context=context,
            tool_registry_getter=tool_registry_getter,
            chair_config=chair_config,
            cross_review_rounds=cross_review_rounds,
            cross_review_prompt_template=cross_review_prompt_template,
            chair_prompt_template=chair_prompt_template,
            cancel_token=cancel_token,
        )

    async def run_with_verification(
        self,
        worker_type: str,
        worker_config: SubagentConfig,
        worker_task: str,
        verifier_type: str,
        verifier_config: SubagentConfig,
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        max_rounds: int = 2,
        verifier_task_template: str = "",
        cancel_token: CancellationToken | None = None,
        task_id: str | None = None,
    ) -> SubAgentResult:
        """Execute a worker then verify via an adversarial verifier, retrying on failure.

        When ``task_id`` is provided it becomes the visible business node: the
        first worker runs under that id (``internal=False``) so it appears in
        user-facing subagent trees, while retry workers and verifiers spawn as
        framework-internal nodes (``internal=True``) that stay hidden; the final
        outcome is mirrored onto the business node.
        """
        from .orchestrator import run_with_verification

        return await run_with_verification(
            self._as_manager(),
            worker_type=worker_type,
            worker_config=worker_config,
            worker_task=worker_task,
            verifier_type=verifier_type,
            verifier_config=verifier_config,
            context=context,
            tool_registry_getter=tool_registry_getter,
            max_rounds=max_rounds,
            verifier_task_template=verifier_task_template,
            cancel_token=cancel_token,
            task_id=task_id,
        )

    def drain_notifications(self) -> str | None:
        """Drain all pending completion notifications."""
        return self._notification_manager.drain_notifications()
