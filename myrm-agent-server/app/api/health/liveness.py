"""Agent Liveness SSOT — single aggregated endpoint for global agent state.

[INPUT]
@services.agent.gateway::AgentGateway (POS: Agent 执行网关，并发控制与生命周期)
@core.agent.run_activity::active_background_agent_runs (POS: 不经 AgentGateway 的 agent 运行数：cron / 看板 / IM 渠道 / 评测 + 运行中的子 Agent)
@core.channel_bridge::get_channel_gateway (POS: 渠道网关单例，管理所有消息渠道)
@lifecycle.monitors::get_memory_pressure_monitor_instance (POS: 内存压力监控)
@myrm_agent_harness.observability.diagnostics.gateway_health::GatewayHealthInspector (POS: gateway runtime vitals probe)

[OUTPUT]
GET /api/v1/health/liveness — aggregated agent liveness state (includes backgroundRunCount, pendingOutboundCount, gatewayRuntime vitals)

[POS]
Agent 全局存活状态 SSOT 端点。聚合 AgentGateway 活跃会话、不经网关的 agent 运行（cron / 看板 / IM 渠道 / 评测 / 子 Agent）、
排空状态、渠道健康摘要、内存压力等级为单一 JSON 响应（四态：busy/idle/degraded/draining），
供前端 tray/Pet/tab-badge 指示器和运维监控使用。
"""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter
from myrm_agent_harness.api.hooks import count_running_background_shell_jobs
from myrm_agent_harness.observability.diagnostics.gateway_health import GatewayRedactedHealthDTO

from app.core.agent.run_activity import active_background_agent_runs
from app.services.agent.gateway import get_agent_gateway

logger = logging.getLogger(__name__)

router = APIRouter(tags=["liveness"])

_BOOT_MONOTONIC = time.monotonic()


@router.get("/liveness")
async def agent_liveness() -> dict[str, object]:
    """Global agent liveness state (SSOT).

    Returns a single JSON object that answers:
    - Is any agent currently running? (state: busy / idle / degraded / draining)
    - Which sessions are active?
    - Are all channels healthy?
    - Is the system under memory pressure?

    Designed for:
    - Frontend tray / Pet status indicator (HV-02)
    - Cloud monitoring / curl health probes
    - Multi-pane workspace status bar
    """
    from myrm_agent_harness.observability.diagnostics.gateway_health import (
        GatewayHealthInspector,
        GatewayHealthStatus,
    )

    gateway = get_agent_gateway()
    gateway_runtime_dto = await GatewayHealthInspector.inspect()
    gateway_runtime = gateway_runtime_dto.to_dict()

    active_sessions = gateway.get_active_sessions()
    active_count = gateway.active_count
    background_run_count = active_background_agent_runs()
    background_shell_job_count = count_running_background_shell_jobs()
    max_concurrent = gateway.config.max_per_user
    available_slots = gateway.get_available_slots()

    channels_summary = _build_channels_summary()
    memory = _build_memory_summary()
    pending_outbound = await _count_pending_outbound()

    has_degraded_channel = (
        any(ch.get("status") in ("degraded", "error") for ch in channels_summary.values()) if channels_summary else False
    )
    gateway_runtime_unhealthy = gateway_runtime_dto.status != GatewayHealthStatus.HEALTHY

    if gateway.is_draining:
        state = "draining"
    elif active_count > 0 or background_run_count > 0 or background_shell_job_count > 0:
        state = "busy"
    elif has_degraded_channel or memory.get("level") in ("WARNING", "CRITICAL", "EMERGENCY") or gateway_runtime_unhealthy:
        state = "degraded"
    else:
        state = "idle"

    _maybe_record_gateway_prometheus(gateway_runtime_dto)

    return {
        "state": state,
        "agents": {
            "activeCount": active_count,
            "backgroundRunCount": background_run_count,
            "maxConcurrent": max_concurrent,
            "availableSlots": available_slots,
            "sessions": active_sessions,
        },
        "channels": channels_summary,
        "memory": memory,
        "gatewayRuntime": gateway_runtime,
        "pendingOutboundCount": pending_outbound,
        "backgroundShellJobCount": background_shell_job_count,
        "uptimeSeconds": round(time.monotonic() - _BOOT_MONOTONIC, 1),
    }


def _maybe_record_gateway_prometheus(
    gateway_runtime_dto: GatewayRedactedHealthDTO,
) -> None:
    """Record gateway vitals to Prometheus when server metrics are enabled."""
    try:
        from app.core.monitoring import is_metrics_enabled
        from app.core.monitoring.gateway_vitals_metrics import record_gateway_vitals

        if is_metrics_enabled():
            record_gateway_vitals(gateway_runtime_dto)
    except Exception:
        logger.debug("Gateway vitals Prometheus export skipped", exc_info=True)


def _build_channels_summary() -> dict[str, dict[str, object]]:
    """Lightweight channel status aggregation from in-memory data."""
    try:
        from app.core.channel_bridge import get_channel_gateway

        gw = get_channel_gateway()
        statuses = gw.get_status()
        return {name: {"status": status.value} for name, status in statuses.items()}
    except Exception:
        return {}


def _build_memory_summary() -> dict[str, object]:
    """Current memory pressure level from the lifecycle monitor."""
    try:
        from app.lifecycle.monitors import get_memory_pressure_monitor_instance

        monitor = get_memory_pressure_monitor_instance()
        if monitor is not None:
            return {
                "level": monitor.current_level.name,
                "percent": round(monitor.current_memory_percent, 1),
            }
    except Exception:
        pass
    return {"level": "unknown", "percent": 0.0}


async def _count_pending_outbound() -> int:
    """Count disk-persisted outbound deliveries awaiting send."""
    try:
        from app.core.channel_bridge import get_channel_gateway

        return await get_channel_gateway().bus.durable_outbound.count_pending()
    except Exception:
        return 0
