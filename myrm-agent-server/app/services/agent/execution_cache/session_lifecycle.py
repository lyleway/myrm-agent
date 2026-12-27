"""Hand a pooled run's unit back to the cache and finalize GeneralAgent sessions per execution mode.

[INPUT]
- execution_cache.registry::get_execution_cache (POS: chat 级 BuiltExecutionUnit 池)
- execution_cache.unit_ops::capture_built_unit, detach_wrapper_refs (POS: wrapper ↔ unit 捕获与解除引用)
- execution_cache.fingerprint::build_execution_scope_key (POS: 执行 scope 键)
- execution_cache.types::ExecutionMode (POS: pooled / ephemeral 执行模式)
- ai_agents.general_agent.agent::GeneralAgent (POS: 被收尾的 agent 包装，只作类型标注)

[OUTPUT]
- resolve_execution_mode, hand_back_pooled_unit, finalize_agent_session

[POS]
execution_cache 会话收尾。池化回合的单元在流水线持有 scope 回合锁时交还（写回会话并标记回合终点，停在中断上则标 parked 并把回合的安全覆盖记进单元；
交还不含可挂起的 await，回合被取消也照常完成），finalize 先兜底交还未走到流水线终点的 wrapper，再释放外部 agent 池并解除其引用；
临时模式关闭 agent。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.services.agent.execution_cache.fingerprint import build_execution_scope_key
from app.services.agent.execution_cache.registry import get_execution_cache
from app.services.agent.execution_cache.types import ExecutionMode
from app.services.agent.execution_cache.unit_ops import capture_built_unit, detach_wrapper_refs

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent

logger = logging.getLogger(__name__)


def resolve_execution_mode(extra_context: dict[str, object] | None) -> ExecutionMode:
    if extra_context is None:
        return ExecutionMode.POOLED
    raw = extra_context.get("execution_mode")
    if raw == ExecutionMode.EPHEMERAL or raw == "ephemeral":
        return ExecutionMode.EPHEMERAL
    return ExecutionMode.POOLED


async def hand_back_pooled_unit(agent: GeneralAgent, scope_key: str) -> None:
    """Return a pooled run's unit to the cache: persist the sessions the wrapper holds, then mark the run's end.

    The stream pipeline calls it inside the scope's turn guard, so the scope's next turn, a resume of the answer above
    all, finds the unit settled the moment the guard opens. A run that ended at an interrupt still waiting for its
    answer marks the unit parked, for ``ChatAgentExecutionCache.acquire(reuse_parked=True)``, and leaves the turn's
    security overlay in it for the resume. The request's finalize calls it too, for a stream abandoned before its end;
    whichever comes first does the work, once per run. Neither cache call it makes can suspend, so a run that is
    cancelled at its end still settles its unit.
    """
    if agent._unit_handed_back:
        return
    agent._unit_handed_back = True
    cache = get_execution_cache()
    parked = agent._turn_awaits_answer
    if agent.agent is not None:
        try:
            await cache.refresh_unit(scope_key, capture_built_unit(agent, agent.agent, parked=parked))
        except Exception:
            logger.warning("execution_cache_refresh failed scope=%s", scope_key, exc_info=True)
    try:
        await cache.release(scope_key, parked=parked)
    except Exception:
        logger.warning("execution_cache_release failed scope=%s", scope_key, exc_info=True)


async def finalize_agent_session(
    agent: GeneralAgent,
    *,
    chat_id: str | None,
    agent_id: str | None,
    extra_context: dict[str, object] | None = None,
) -> None:
    """End a request's agent session: a pooled wrapper lets go of its unit, an ephemeral agent is fully closed.

    A pooled run's unit goes back to the cache from the stream pipeline; the hand-back here only covers a wrapper whose
    pipeline never reached it (a forced delegate run, a stream abandoned before its end). It comes before the release of
    the external-agent pool, which can wait: a cancellation landing there must not cost the run its unit.
    """
    mode = resolve_execution_mode(extra_context)
    if mode == ExecutionMode.POOLED:
        scope_key = build_execution_scope_key(chat_id, agent_id)
        if scope_key is not None:
            await hand_back_pooled_unit(agent, scope_key)
        try:
            await agent.release_pooled_session()
        except Exception:
            logger.warning("release_pooled_session failed chat=%s", chat_id, exc_info=True)
        detach_wrapper_refs(agent)
        return

    await agent.close()
