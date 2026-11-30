"""Application shutdown helpers.

[INPUT]
- app.lifecycle (POS: 应用生命周期编排)
- app.core.channel_bridge.setup (POS: Channel Gateway 启动/停止)
- app.core.cron.adapters.setup (POS: Cron Scheduler 管理)
- app.services.chat.compact.run::drain_compact_runs (POS: 进行中的手动压缩运行登记，等运行做完)

[OUTPUT]
- safe_stop_cron: 安全停止 Cron Scheduler
- safe_stop_gateway: 安全停止 Channel Gateway
- safe_stop_task_worker: 安全停止任务 Worker
- safe_close_checkpointer: 安全关闭 Checkpointer
- safe_close_external_agent_pools: 安全关闭外部 CLI/ACP Agent 运行时池
- safe_close_terminals: 安全结束所有交互终端（shell 与它拉起的作业）
- safe_stop_maintenance_daemon: 安全停止维护守护进程
- safe_drain_compact_runs: 等待进行中的手动压缩运行结束
- safe_wait_background_tasks: 等待 Harness 后台任务完成
- safe_close_model_transport: 有界等待地关闭模型传输层的共享 HTTP 客户端
- safe_shutdown_observability: 安全关闭 OpenTelemetry

[POS]
应用关闭辅助层。提供各组件的关闭函数，失败有两种去处：`safe_close_external_agent_pools`、`safe_close_terminals`、`safe_drain_compact_runs`、`safe_wait_background_tasks`、`safe_shutdown_observability`、`safe_close_model_transport` 自己捕获并记录；`safe_stop_cron`、`safe_stop_gateway`、`safe_stop_task_worker`、`safe_stop_maintenance_daemon` 与 `safe_close_checkpointer` 的清理回调直接抛出，由 `_shutdown` 在 `asyncio.gather(..., return_exceptions=True)` 的结果里收集并记录。所以任一组件失败都不会中断 shutdown 流程。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

# The desktop shell waits only seconds for a self-exit; a close that hangs must not delay the database flush after it.
_MODEL_TRANSPORT_CLOSE_TIMEOUT_SECONDS = 2.0


async def safe_stop_cron() -> None:
    from app.core.cron.adapters.setup import get_cron_scheduler

    await get_cron_scheduler().stop()
    logger.info("Cron scheduler stopped")


async def safe_stop_gateway() -> None:
    from app.core.channel_bridge.setup import stop_channel_gateway

    await stop_channel_gateway()


async def safe_stop_task_worker() -> None:
    from app.lifecycle.task_worker import stop_task_worker

    await stop_task_worker()
    logger.info("Task worker stopped")


async def safe_close_checkpointer(cleanup_fn: Callable[[], Awaitable[None]] | None) -> None:
    if cleanup_fn is not None:
        await cleanup_fn()
    try:
        from myrm_agent_harness.api import close_subagent_checkpointer

        await close_subagent_checkpointer()
    except Exception as exc:
        logger.debug("[Shutdown] Subagent checkpointer close error: %s", exc)


async def safe_close_external_agent_pools() -> None:
    """Close every chat-scoped external CLI/ACP runtime pool (in-flight turns are already drained)."""
    try:
        from app.services.external_agents import get_chat_runtime_pool_registry

        await get_chat_runtime_pool_registry().close_all()
        logger.info("[Shutdown] External agent runtime pools closed")
    except Exception as e:
        logger.warning("[Shutdown] External agent runtime pool close failed: %s", e)


async def safe_close_terminals() -> None:
    """End every interactive terminal: a shell left behind would outlive the server that its user's tab was attached to."""
    try:
        from app.services.terminal import close_all_terminals

        await close_all_terminals()
        logger.info("[Shutdown] Terminals closed")
    except Exception as e:
        logger.warning("[Shutdown] Terminal close failed: %s", e)


async def safe_stop_maintenance_daemon() -> None:
    from app.services.background.daemon import maintenance_daemon

    await maintenance_daemon.stop(timeout_seconds=5.0)


async def safe_drain_compact_runs() -> None:
    """Wait for the manual compactions in flight: the summary a model was paid to write is lost with the process."""
    try:
        from app.services.chat.compact.run import drain_compact_runs

        await drain_compact_runs()
    except Exception as e:
        logger.warning("[Shutdown] Compaction run drain failed: %s", e)


async def safe_wait_background_tasks() -> None:
    """Wait for Harness background tasks (skill review, memory extraction) to complete."""
    try:
        from myrm_agent_harness.agent.skill_agent import wait_all_background_tasks

        await wait_all_background_tasks(timeout_seconds=30.0)
        logger.info("[Shutdown] Harness background tasks waited")
    except Exception as e:
        logger.warning("[Shutdown] Harness background tasks wait failed: %s", e)


async def safe_shutdown_observability() -> None:
    """Gracefully shutdown OpenTelemetry tracing and metrics providers with bounded timeout."""
    try:
        from myrm_agent_harness.infra.tracing import shutdown_observability

        results = shutdown_observability(timeout_ms=1500.0)
        logger.info("[Shutdown] Observability providers shutdown complete: %s", results)
    except Exception as e:
        logger.warning("[Shutdown] Observability shutdown failed: %s", e)


async def safe_close_model_transport() -> None:
    """Close the model transport's shared HTTP clients within a bounded wait, once no component can still call a model."""
    try:
        from myrm_agent_harness.toolkits.llms.transport import aclose_clients

        await asyncio.wait_for(aclose_clients(), timeout=_MODEL_TRANSPORT_CLOSE_TIMEOUT_SECONDS)
        logger.info("[Shutdown] Model transport clients closed")
    except Exception as e:
        logger.warning("[Shutdown] Model transport close failed: %s", e)
