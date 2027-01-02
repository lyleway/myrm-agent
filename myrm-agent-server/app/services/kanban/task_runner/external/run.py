"""Run a kanban task on an external agent.

[INPUT]
- myrm_agent_harness.api::KanbanStore (POS: Kanban persistence protocol.)
- myrm_agent_harness.toolkits.acp.types::delegation_session_id (POS: the session id a delegation to one agent runs under)
- myrm_agent_harness.utils::CancellationToken (POS: the token whose cancellation stops a delegated turn)
- app.ai_agents.general_agent.external_agents::build_runtime_pool, resolve_external_agent_backends (POS: the agents a pool can run, the pool every delegating entry builds)
- app.core.channel_bridge.config_loader::load_user_configs (POS: the user's external agents and security policy)
- app.services.external_agents.delegation::stage_images, delegation_prompt, stream_direct_delegate (POS: one external agent turn, as the chat's direct delegation runs it)
- app.services.external_agents.permission_broker::ChatPermissionBroker (POS: a person decides the agent's requests through the approval pipeline; task requests bind task_id, never chat_id)
- app.services.external_agents.cli_session_store::TaskCliSessionStore (POS: the agent's CLI session ids, kept on the task row)
- app.services.external_agents.runtime_pool_registry::close_runtime_pool_bounded (POS: bounded teardown of a pool)
- task_runner.usage::record_run_usage (POS: leaves the run's token usage on the stored task)
- task_runner.external.{fold, gate, permissions, outcome} (POS: the policy gate, the turn's events and what they amount to)

[OUTPUT]
- run_on_external_agent: runs one task's turn on its external agent and returns what that means for the task

[POS]
The external half of ``KanbanTaskRunner.run``: the task's own words go to the external agent the way a user's turn does
in a chat (same policy gate, same pool, same turn stream), without a Myrm worker agent in between. The pool belongs to
the run and is closed with it; the agent's CLI session lives on the task, so the next run of a task that was blocked or
failed carries on the same conversation. The agent runs in the mode the person fixed on the task when they made it,
whatever mode Settings give it for the chats the user sits in: ``safe`` unless they let the agent act unasked on that
very task. In ``safe`` nobody watches a task, so each request it makes goes to the person through the approval
pipeline, and a request nobody answers holds the task for the person instead of letting the agent run on without them;
in ``allow_all`` the person has chosen that the agent waits for nobody.
"""

from __future__ import annotations

import logging
import time
from contextlib import aclosing
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.types import delegation_session_id
from myrm_agent_harness.utils import CancellationToken

from app.ai_agents.general_agent.external_agents import build_runtime_pool, resolve_external_agent_backends
from app.core.agent.tool_description_locale import resolve_agent_params_locale
from app.core.channel_bridge.config_cache import invalidate_user_configs_cache
from app.core.channel_bridge.config_loader import load_user_configs
from app.core.channel_bridge.executor_helpers import extract_external_agents
from app.platform_utils.workspace_root import get_workspace_root
from app.services.external_agents.cli_session_store import TaskCliSessionStore
from app.services.external_agents.delegation import delegation_prompt, stage_images, stream_direct_delegate
from app.services.external_agents.permission_broker import ChatPermissionBroker
from app.services.external_agents.runtime_pool_registry import close_runtime_pool_bounded
from app.services.kanban.task_runner.agent_run import KANBAN_CHANNEL
from app.services.kanban.task_runner.external.fold import TurnFold
from app.services.kanban.task_runner.external.gate import policy_denial
from app.services.kanban.task_runner.external.outcome import (
    DENIED_BLOCK_REASON,
    UNAVAILABLE_BLOCK_REASON,
    blocked_for_user,
    external_outcome,
)
from app.services.kanban.task_runner.external.permissions import UnansweredWatch
from app.services.kanban.task_runner.external.prompt import with_completion_note
from app.services.kanban.task_runner.usage import record_run_usage

if TYPE_CHECKING:
    from collections.abc import Sequence

    from myrm_agent_harness.api import KanbanStore
    from myrm_agent_harness.toolkits.acp.types import DelegationPool
    from myrm_agent_harness.toolkits.kanban.types import ExternalPermissionMode, KanbanTask, TaskExecutionResult

logger = logging.getLogger(__name__)

# The memory a memory-sharing agent is given is the default Myrm agent's: a task has no Myrm agent of its own.
_MEMORY_AGENT_ID = "default"


async def run_on_external_agent(
    store: KanbanStore,
    task: KanbanTask,
    query: str | list[dict[str, object]],
    *,
    workspace_root: str | None,
    extra_roots: Sequence[str] = (),
) -> TaskExecutionResult:
    """Run ``query`` on ``task.external_agent`` in ``workspace_root`` and return what the turn means for the task.

    ``extra_roots`` are the folders of the task's further repositories, which the agent is given beside the workspace.
    """
    agent = task.external_agent
    assert agent, "run_on_external_agent needs a task that names an external agent"

    invalidate_user_configs_cache()
    configs = await load_user_configs()
    if (denial := policy_denial(agent, configs.security_config_dict)) is not None:
        # The user's words for this cause are in Settings; the engine's own wording belongs in the log.
        logger.warning(
            "Task %s: external agent %s refused by the security policy: cause=%s reason=%s",
            task.task_id[:8],
            agent,
            denial.cause.value,
            denial.reason,
        )
        return blocked_for_user(DENIED_BLOCK_REASON)

    agent_cfgs = await resolve_external_agent_backends(extract_external_agents(configs.external_agents_dict))
    pool = build_runtime_pool(
        _asking_unless_allowed(agent_cfgs or [], agent=agent, mode=task.external_permission_mode),
        memory_agent_id=_MEMORY_AGENT_ID,
        session_store=TaskCliSessionStore(task.task_id),
    )
    try:
        if agent not in pool.available_backends:
            logger.warning("Task %s: external agent %s is not available", task.task_id[:8], agent)
            return blocked_for_user(UNAVAILABLE_BLOCK_REASON)
        return await _run_turn(
            store,
            pool,
            task,
            agent,
            query,
            workspace=workspace_root or str(get_workspace_root()),
            roots=extra_roots,
            locale=resolve_agent_params_locale(personal_settings=configs.personal_settings_dict or {}, channel=KANBAN_CHANNEL),
        )
    finally:
        await close_runtime_pool_bounded(pool, scope=f"task:{task.task_id}")


def _asking_unless_allowed(
    agent_cfgs: list[dict[str, object]], *, agent: str, mode: ExternalPermissionMode
) -> list[dict[str, object]]:
    """``agent_cfgs`` with every agent set to ``safe``, except ``agent`` when the person let it act unasked on this task.

    An agent that acts without asking would run a task with nobody there to refuse it, so only the person who made this
    very task can allow that, and only through the mode they fixed on it; the mode a chat's user gave the agent in
    Settings does not carry over to a task.
    """
    return [{**cfg, "permissionMode": mode if cfg.get("name") == agent else "safe"} for cfg in agent_cfgs]


async def _run_turn(
    store: KanbanStore,
    pool: DelegationPool,
    task: KanbanTask,
    agent: str,
    query: str | list[dict[str, object]],
    *,
    workspace: str,
    roots: Sequence[str],
    locale: str,
) -> TaskExecutionResult:
    stop = CancellationToken(request_id=task.task_id)
    watch = UnansweredWatch(
        ChatPermissionBroker(
            agent_id=task.agent_id or _MEMORY_AGENT_ID,
            chat_id=None,
            task_id=task.task_id,
            task_run_id=await _active_run_id(store, task.task_id),
            workspace=workspace,
            subject=task.title,
        ),
        stop,
    )
    fold = TurnFold()
    try:
        async with stage_images(query) as staged:
            turn = stream_direct_delegate(
                pool,
                agent,
                with_completion_note(delegation_prompt(staged.query)),
                session_id=delegation_session_id(agent, task.task_id),
                workspace=workspace,
                roots=roots,
                images=staged.paths,
                permissions=watch,
                cancel_token=stop,
                locale=locale,
            )
            async with aclosing(turn) as events:
                async for event in events:
                    fold.add(event)
                    if (note := fold.take_progress(time.monotonic())) is not None:
                        await _show_progress(store, task, note)
    finally:
        await record_run_usage(store, task.task_id, usage=fold.usage, cost_usd=None)
    return external_outcome(fold, unanswered=watch.unanswered, spans_repos=bool(roots))


async def _active_run_id(store: KanbanStore, task_id: str) -> str | None:
    """The active run a task's permission approvals bind to; older finished runs are never current."""
    try:
        runs = await store.list_runs(task_id)
    except Exception:
        logger.warning("Could not read the active run of task %s", task_id[:8], exc_info=True)
        return None
    for run in reversed(runs):
        if not run.is_finished:
            return run.run_id
    return None


async def _show_progress(store: KanbanStore, task: KanbanTask, note: str) -> None:
    try:
        await store.update_heartbeat(task.task_id, note=note)
    except Exception:
        logger.debug("Could not write the progress note of task %s", task.task_id[:8], exc_info=True)
