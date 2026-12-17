"""
[INPUT] myrm_agent_harness.runtime.events::EventBus (POS: 框架层内部事件总线)
[INPUT] myrm_agent_harness.runtime.events.skill_events::SkillFailureEvent (POS: Framework-level skill failure event DTOs. They carry runtime evidence for business layers without importing product, GUI, approval, or tenant concepts.)
[INPUT] myrm_agent_harness.runtime.events.system_events::MCPAuthExpiredEvent (POS: Framework-level MCP auth expiry event DTO.)
[INPUT] myrm_agent_harness.toolkits.mcp.lifecycle::mcp_lifecycle (POS: MCP lifecycle management for connection pool startup/shutdown)
[INPUT] app.services.event.app_event_bus::ServerEventBus (POS: 业务层 SSE 应用级事件总线)
[INPUT] app.services.agent.gateway::AgentGateway (POS: 获取会话信息和智能体实例)
[INPUT] app.services.agent.evolution.skill_immune_service::handle_skill_failure_event (POS: 技能免疫业务服务。负责运行时技能失败的业务分类、幂等去重、修复提案生成与审批落地，不向 Harness 或 Control Plane 泄露产品语义。)
[OUTPUT] setup_harness_bridge: 启动事件桥接订阅
[OUTPUT] stop_harness_bridge: 停止 Harness 事件总线
[OUTPUT] close_harness_resources: 关闭 Harness 底层资源（事件总线 + MCP 持久连接池）
[POS] 框架事件桥接器。负责监听 Harness 层的微小状态事件，通过时间滑动窗口合并防抖后，聚合丰富数据转化为 Server 层的全量应用事件进行广播；并在应用关闭时统一释放 Harness 底层资源（事件总线 + MCP 持久连接池）。
"""

import asyncio
import logging

from myrm_agent_harness.runtime.events import get_event_bus as get_harness_bus
from myrm_agent_harness.runtime.events.skill_events import SkillFailureEvent
from myrm_agent_harness.runtime.events.system_events import (
    MCPAuthExpiredEvent,
    ResourceMetricsEvent,
    SubagentLifecycleEvent,
)

from app.services.agent.gateway import get_agent_gateway
from app.services.event.app_event_bus import AppEvent, AppEventType
from app.services.event.app_event_bus import get_event_bus as get_server_bus

logger = logging.getLogger(__name__)

# Debounce timer registry: session_id -> asyncio.TimerHandle
_pending_subagent_events: dict[str, asyncio.TimerHandle] = {}
_COALESCE_DELAY_SECONDS = 0.25


def _rest_chat_id(session_id: str) -> str:
    """Map harness session_id (often chat_{uuid}) to REST/WebUI chat_id."""
    from myrm_agent_harness.agent.sub_agents.session_tree import _normalize_rest_chat_id

    return _normalize_rest_chat_id(session_id)


def _subagent_lifecycle_webhook_payload(event: SubagentLifecycleEvent) -> dict[str, object]:
    """Build AppEvent payload for subagent_spawned / subagent_merged outbound webhooks."""
    data = event.data
    payload: dict[str, object] = {
        "chat_id": _rest_chat_id(event.session_id),
        "task_id": event.task_id,
        "agent_type": data.agent_type or "",
        "description": data.description or "",
        "role": data.role or "",
        "control_scope": data.control_scope or "",
    }
    if event.event_name == "complete":
        payload["status"] = data.status or ""
        if data.result is not None:
            payload["result"] = data.result
    return payload


def _subagent_lifecycle_data_to_node(
    event: SubagentLifecycleEvent,
) -> dict[str, object] | None:
    if event.event_name != "policy_denied":
        return None
    data = event.data
    policy = data.policy
    policy_reason = policy.reason if policy else ""
    policy_details = policy.details if policy else ""
    return {
        "task_id": event.task_id,
        "agent_type": data.agent_type or (policy.agent_type if policy else "unknown"),
        "description": data.description,
        "status": "failed",
        "done": True,
        "cancelled": False,
        "role": data.role or (policy.requested_role if policy else ""),
        "control_scope": data.control_scope or (policy.effective_scope if policy else ""),
        "policy_reason": policy_reason,
        "policy_details": policy_details,
        "error": policy_details or policy_reason,
    }


async def _emit_subagent_tree(session_id: str) -> None:
    """Fetch the full tree and publish. Invoked after debounce period.

    The checkpoint lookup is the only point where this build suspends, so it comes first: the live children are read after it and
    published in the same step. An event that lands during the lookup is then in this tree, and one that lands after the publish
    finds the session's slot free; with the children read first, the tree would be out of date on arrival and the page would keep it.
    """
    rest_chat_id = _rest_chat_id(session_id)
    try:
        from myrm_agent_harness.agent.sub_agents.checkpoint.saver import (
            SubagentCheckpointStorage,
        )

        try:
            checkpoints = await SubagentCheckpointStorage().list_checkpoints(session_id=rest_chat_id)
        except Exception:
            logger.debug("Failed to list checkpoints in bridge")
            checkpoints = []

        gateway = get_agent_gateway()
        info = gateway._session_info.get(rest_chat_id)
        if info is None and rest_chat_id != session_id:
            info = gateway._session_info.get(session_id)

        children_data: list[dict[str, object]] = []
        gateway_children: list[dict[str, object]] = []
        agent = info.agent() if info and info.agent else None
        subagent_manager = getattr(agent, "subagent_manager", None)
        if subagent_manager is not None:
            gateway_children = subagent_manager.list_children()

        from myrm_agent_harness.agent.sub_agents.session_tree import merge_active_subagent_children

        children_data.extend(merge_active_subagent_children(rest_chat_id, gateway_children))

        # Checkpointed children the live tree no longer holds complete it
        active_task_ids = {c.get("task_id") for c in children_data if isinstance(c, dict)}
        for c in checkpoints:
            if c.task_id not in active_task_ids:
                status = "interrupted" if c.interruption_reason else "checkpoint"
                node: dict[str, object] = {
                    "task_id": c.task_id,
                    "agent_type": c.agent_type,
                    "status": status,
                    "progress": c.progress,
                    "last_tool": c.last_tool,
                    "done": True,
                    "cancelled": True,
                }
                if c.interruption_reason:
                    node["interruption_reason"] = c.interruption_reason
                if c.recovery_attempts > 0:
                    node["recovery_attempts"] = c.recovery_attempts
                if c.task_description:
                    node["description"] = c.task_description
                children_data.append(node)

        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.SUBAGENTS_UPDATED,
                data={"chat_id": rest_chat_id, "tree": children_data},
            )
        )
    except Exception as e:
        logger.error("Error emitting coalesced subagent tree: %s", e)
    finally:
        _pending_subagent_events.pop(session_id, None)


async def _handle_subagent_event(event: SubagentLifecycleEvent) -> None:
    session_id = event.session_id
    if not session_id:
        return

    if event.event_name == "stale":
        extra = event.data.extra or {}
        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.SUBAGENT_STALE,
                data={
                    "chat_id": _rest_chat_id(session_id),
                    "task_id": event.task_id,
                    "agent_type": event.data.agent_type,
                    "stale_duration_seconds": extra.get("stale_duration_seconds", 0),
                    "wasted_tokens": extra.get("wasted_tokens", 0),
                },
            )
        )
        return

    if event.event_name == "spawn":
        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.SUBAGENT_SPAWNED,
                data=_subagent_lifecycle_webhook_payload(event),
            )
        )
    elif event.event_name == "complete":
        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.SUBAGENT_MERGED,
                data=_subagent_lifecycle_webhook_payload(event),
            )
        )

    policy_node = _subagent_lifecycle_data_to_node(event)
    if policy_node is not None:
        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.SUBAGENTS_UPDATED,
                data={"chat_id": _rest_chat_id(session_id), "tree": [policy_node]},
            )
        )
        return

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    # Fixed-Window Throttle: If a timer is already running, do nothing.
    # The running timer will eventually fire, collecting the latest state.
    if session_id in _pending_subagent_events:
        return

    # Schedule the tree building and emission after a short delay
    _pending_subagent_events[session_id] = loop.call_later(
        _COALESCE_DELAY_SECONDS,
        lambda: asyncio.create_task(_emit_subagent_tree(session_id)),
    )


async def _handle_resource_event(event: ResourceMetricsEvent) -> None:
    try:
        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.MEMORY_HISTORY_UPDATED,
                data={"history": event.history},
            ),
            replay=False,
        )
    except Exception as e:
        logger.error("Failed to publish memory history: %s", e)


async def _handle_skill_failure_event(event: SkillFailureEvent) -> None:
    try:
        from app.services.agent.evolution.skill_immune_service import (
            handle_skill_failure_event,
        )

        await handle_skill_failure_event(event)
    except Exception as exc:
        logger.error("Failed to handle skill failure event: %s", exc, exc_info=True)


async def _handle_mcp_auth_expired_event(event: MCPAuthExpiredEvent) -> None:
    try:
        get_server_bus().publish(
            AppEvent(
                event_type=AppEventType.MCP_AUTH_REQUIRED,
                data=event.to_dict(),
            )
        )
    except Exception as e:
        logger.error("Failed to publish MCP auth expired event: %s", e)


def setup_harness_bridge() -> None:
    """Setup subscriptions from Harness EventBus to ServerEventBus."""
    bus = get_harness_bus()
    bus.start()
    bus.subscribe(SubagentLifecycleEvent, _handle_subagent_event)
    bus.subscribe(ResourceMetricsEvent, _handle_resource_event)
    bus.subscribe(SkillFailureEvent, _handle_skill_failure_event)
    bus.subscribe(MCPAuthExpiredEvent, _handle_mcp_auth_expired_event)

    from myrm_agent_harness.agent.sub_agents.checkpoint.orphan_recovery import (
        OrphanRecoveryManager,
    )

    OrphanRecoveryManager.get_instance().schedule_scan()

    logger.info("Harness event bridge setup complete.")


async def stop_harness_bridge() -> None:
    """Stop the Harness EventBus."""
    bus = get_harness_bus()
    await bus.stop()
    logger.info("Harness event bridge stopped.")


async def close_harness_resources() -> None:
    """Close all underlying Harness resources like database connections."""
    try:
        await stop_harness_bridge()
    except Exception as e:
        logger.error("Error during harness bridge teardown: %s", e)

    # Persistent MCP sessions keep subprocesses/connections warm for their whole
    # lifetime, so they must be drained on shutdown (otherwise reloads leak them).
    try:
        from myrm_agent_harness.toolkits.mcp.lifecycle import mcp_lifecycle

        await mcp_lifecycle.shutdown()
    except Exception as e:
        logger.error("Error during MCP connection pool teardown: %s", e)
