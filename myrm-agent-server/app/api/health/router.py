"""健康检查端点

提供多层级健康检查接口，用于：
- 容器编排（K8s liveness/readiness probe）
- 运维监控（Prometheus、Grafana）
- 系统诊断和调试

端点：
- GET /api/v1/health - 基础健康检查
- GET /api/v1/health/liveness - Agent 全局存活状态 SSOT（聚合 Agent/渠道/内存）
- GET /api/v1/health/ready - 就绪检查（readiness），检查所有依赖服务；数据库就绪即视为首屏将要加载，后台预热随后启动
- GET /api/v1/health/info - 系统配置信息（部署模式、数据驻留、可选语音组件安装状态、引擎版本；不导入可选包）
- GET /api/v1/health/doctor - 聚合 Harness + Server 诊断（fail-only SSE 告警策略）
- GET /api/v1/health/browser - 浏览器运行时健康状态
- GET /api/v1/health/browser/doctor - 完整浏览器诊断
- GET /api/v1/health/browser/orphans - 列出孤儿自动化进程
- DELETE /api/v1/health/browser/orphans - 清理孤儿进程（需要 confirm 参数）
- POST /api/v1/health/browser/test-cloud-connection - 测试云浏览器连接
- POST /api/v1/health/browser/test-proxy-connection - 测试浏览器代理连接

浏览器相关端点实现在 `app.api.health.browser`（本文件挂载子路由）。
"""

import importlib.util
import ipaddress
import logging
import os

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text

from app.api.health.browser import router as browser_router
from app.api.health.liveness import router as liveness_router
from app.api.health.memory import router as memory_router
from app.api.health.pressure import router as pressure_router
from app.api.health.update_status import router as update_status_router
from app.database.connection import get_session
from app.services.repair import (
    RepairActionExecuteRequest,
    RepairActionExecuteResult,
    execute_repair_action,
)
from app.services.repair.actions import RepairActionId, build_repair_actions

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])
router.include_router(browser_router)
router.include_router(liveness_router)
router.include_router(memory_router)
router.include_router(pressure_router)
router.include_router(update_status_router)


def _is_loopback_client(request: Request) -> bool:
    client = request.client
    if client is None:
        return False
    try:
        return ipaddress.ip_address(client.host).is_loopback
    except ValueError:
        return False


_FORWARDING_HEADERS = frozenset(
    {
        "cf-connecting-ip",
        "cf-ray",
        "cf-visitor",
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-real-ip",
        "x-myrm-ingress",
    }
)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _host_only(host_header: str) -> str:
    clean = host_header.strip().lower()
    if clean.startswith("["):
        end = clean.find("]")
        return clean[1:end] if end != -1 else clean
    if clean.count(":") == 1:
        return clean.split(":", 1)[0]
    return clean


async def _is_direct_loopback_request(request: Request) -> bool:
    """Only strictly direct loopback requests may see the service identity.

    A reverse proxy, Cloudflare tunnel, Tailscale Serve or relay can terminate at 127.0.0.1;
    require loopback peer + loopback Host + no forwarding headers + AdmissionPath.LOOPBACK_DIRECT
    so pid/boot/started/instance_id never leak through a tunneled or proxied response.
    """
    client = request.client
    if client is None or not _is_loopback_client(request):
        return False
    headers = request.headers
    if _host_only(headers.get("host", "")) not in _LOOPBACK_HOSTS:
        return False
    if any(name in _FORWARDING_HEADERS and value.strip() for name, value in headers.items()):
        return False
    from app.config.deploy_mode import is_local_mode, is_sandbox
    from app.core.infra.ingress import get_public_ingress_base_url
    from app.remote_access.trust_zone import AdmissionPath, resolve_admission_path

    if is_local_mode():
        public_ingress_base_url = ""
    else:
        public_ingress_base_url = await get_public_ingress_base_url()
    admission = resolve_admission_path(
        path=request.url.path,
        client_ip=client.host,
        host_header=headers.get("host", ""),
        headers=headers,
        public_ingress_base_url=public_ingress_base_url,
        is_sandbox=is_sandbox(),
    )
    return admission is AdmissionPath.LOOPBACK_DIRECT


@router.get("")
async def health_check(request: Request) -> dict[str, object]:
    """健康检查端点

    基础健康检查，只检查服务是否运行。

    Returns:
        dict: 包含状态信息和功能特性的字典
    """
    from app.server.runtime_dev_info import get_runtime_dev_info
    from app.server.stack_epoch import read_stack_epoch
    from app.server.status import system_status

    dev = get_runtime_dev_info()
    payload: dict[str, object] = {
        "status": "healthy",
        "message": "MyrmAgent backend is running",
        "dev_mode": dev["dev_mode"],
        "listen_port": dev["listen_port"],
        "listen_host": dev["listen_host"],
        "backend_port": dev["backend_port"],
        "webui_dev_port": dev["webui_dev_port"],
        "features": {
            "websocket_enabled": True,
        },
        "system_status": {
            "database_recovered": system_status.database_recovered,
            "database_degraded": system_status.database_degraded,
            "vector_degraded": system_status.vector_degraded,
        },
    }
    stack_epoch = read_stack_epoch()
    if stack_epoch is not None:
        payload["stack_epoch"] = stack_epoch
    runtime_id = os.environ.get("MYRM_RUNTIME_NAMESPACE", "").strip()
    if runtime_id:
        payload["runtime_id"] = runtime_id
    if await _is_direct_loopback_request(request):
        from app.services.system_service.identity import current_service_identity_summary

        identity = current_service_identity_summary()
        if identity is not None:
            payload["service_identity"] = identity
    return payload


@router.get("/ready")
async def readiness_check() -> dict[str, bool | dict[str, bool]]:
    """就绪检查端点

    检查所有依赖服务是否就绪（数据库、向量库、图数据库等）。
    数据库就绪时前端放行首屏，后台预热据此在首屏请求处理完后再启动，不与首屏争抢事件循环。

    Returns:
        dict: 包含就绪状态的字典
    """
    checks: dict[str, bool] = {}

    # 检查数据库连接
    try:
        async with get_session() as session:
            await session.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception as e:
        logger.warning("Database check failed: %s", e)
        checks["database"] = False

    # 检查 Qdrant 连接
    try:
        from app.core.retriever.vector.defaults import create_default_vector_store

        _ = await create_default_vector_store()
        checks["qdrant"] = True
    except Exception as e:
        logger.warning("Qdrant check failed: %s", e)
        checks["qdrant"] = False

    # 检查图数据库连接
    try:
        from app.core.retriever import get_graph_store

        graph_store = get_graph_store(memory_enabled=True)

        if graph_store:
            # 异步健康检查
            is_healthy = await graph_store.health_check()
            checks["graph_db"] = is_healthy
        else:
            # 未启用图功能
            checks["graph_db"] = True  # 不影响就绪状态
    except Exception as e:
        logger.warning("Graph database check failed: %s", e)
        checks["graph_db"] = False

    # 所有检查都通过才算就绪
    all_ready = all(checks.values())

    if checks["database"]:
        from app.server.lifespan.background import start_warmup_after_first_screen

        start_warmup_after_first_screen()

    return {
        "ready": all_ready,
        "checks": checks,
    }


def _is_installed(module_name: str) -> bool:
    """Whether an optional package can be found, without importing it.

    The desktop shell asks for ``/health/info`` while the first screen is loading, and the handler runs on the event
    loop. Importing faster-whisper loads ctranslate2 and PyAV (FFmpeg); the operating system checks each native library
    the first time it is loaded, so one import here held every other request for seconds on a fresh install.
    """
    try:
        return importlib.util.find_spec(module_name) is not None
    except ValueError:
        # A module put into sys.modules without a spec is already loaded, so it is importable by definition.
        return True


@router.get("/info")
async def system_info() -> dict[str, object]:
    """系统信息端点

    返回当前部署模式和配置信息，用于：
    - 运维诊断和调试
    - 监控面板显示系统配置
    - CI/CD 流程验证部署配置
    - 前端设置页读取部署模式、数据驻留、本地语音组件安装状态与引擎版本
    - 桌面壳在首屏加载期间读取引擎版本（因此本端点不导入任何可选包、不初始化分词器）

    与其余诊断端点一样走正常准入，不属于公开探针。

    Returns:
        dict: 系统配置信息
            - deploy_mode: 部署模式（local/tauri/sandbox）
            - data_region: 数据驻留区域
            - local_stt_available: 本地语音识别组件是否已安装（local-stt extra）
            - edge_tts_available: Edge TTS 可选组件是否已安装（voice-tts extra）
            - local_tts_available: 本地 Piper TTS 是否已安装（voice-tts-local extra）
    """
    from myrm_agent_harness import __version__ as harness_version

    from app.config.deploy_mode import get_deploy_mode

    return {
        "server_version": "0.1.0",
        "harness_version": harness_version,
        "deploy_mode": get_deploy_mode().value,
        "local_stt_available": _is_installed("faster_whisper"),
        "edge_tts_available": _is_installed("edge_tts"),
        "local_tts_available": _is_installed("piper"),
        "data_region": os.getenv("MYRM_DATA_REGION", "local"),
    }


@router.get("/metrics")
async def system_metrics() -> dict[str, object]:
    """获取系统级监控指标

    暴露给 Control Plane 用于沙箱健康度监控；与其余诊断端点一样走正常准入（不属于公开探针）。
    包括：
    - DLQ (死信队列) 堆积量
    - memory_pressure: 内存压力等级和使用率
    - 数据库连接池状态 (可选)
    """
    from app.core.channel_bridge import get_channel_gateway
    from app.lifecycle.monitors import get_memory_pressure_monitor_instance

    dlq_metrics: dict[str, object] = {"failed_count": 0, "status": "healthy"}

    try:
        gateway = get_channel_gateway()
        if gateway and gateway.bus and gateway.bus._dlq:
            failed_count = await gateway.bus._dlq.get_failed_count()
            dlq_metrics["failed_count"] = failed_count
            if failed_count > 500:
                dlq_metrics["status"] = "unhealthy"
            elif failed_count > 100:
                dlq_metrics["status"] = "degraded"
    except Exception as e:
        dlq_metrics["error"] = str(e)
        dlq_metrics["status"] = "unknown"

    memory_metrics: dict[str, object] = {"level": "unknown", "percent": 0.0}
    monitor = get_memory_pressure_monitor_instance()
    if monitor is not None:
        memory_metrics = {
            "level": monitor.current_level.name,
            "percent": round(monitor.current_memory_percent, 1),
        }

    return {"dlq": dlq_metrics, "memory_pressure": memory_metrics}


@router.get("/memory/search")
async def memory_search_diagnostics() -> dict[str, object]:
    """Memory search quality diagnostics.

    Returns a snapshot of retrieval metrics: zero-result rate, score
    distribution, latency percentiles, and per-type hit rates.
    """
    from myrm_agent_harness.toolkits.memory.metrics import get_search_metrics

    snapshot = get_search_metrics().snapshot()
    return {
        "total_searches": snapshot.total_searches,
        "zero_result_count": snapshot.zero_result_count,
        "zero_result_rate": snapshot.zero_result_rate,
        "avg_score": snapshot.avg_score,
        "min_score": snapshot.min_score,
        "max_score": snapshot.max_score,
        "avg_result_count": snapshot.avg_result_count,
        "avg_latency_ms": snapshot.avg_latency_ms,
        "p95_latency_ms": snapshot.p95_latency_ms,
        "hit_rate_by_type": snapshot.hit_rate_by_type,
    }


@router.get("/doctor")
async def system_doctor() -> dict[str, object]:
    """
    聚合底层 Harness 框架与 Server 业务层的健康检查报告，
    返回给前端的“系统状态大屏”呈现。
    """
    from myrm_agent_harness.observability.diagnostics.protocols import (
        redact_health_report,
    )

    from app.core.infra.health.health_alert_policy import publish_health_alerts
    from app.core.infra.health.health_presenter import present_health_report
    from app.core.infra.health.health_snapshot import collect_health_snapshot

    snapshot = await collect_health_snapshot()
    harness_reports = list(snapshot.harness_reports)
    server_reports = list(snapshot.server_reports)

    publish_health_alerts(snapshot.server_reports, layer="server")
    publish_health_alerts(snapshot.harness_reports, layer="harness")

    repair_actions = await build_repair_actions(harness_reports, server_reports)

    harness_payload: list[object] = [
        redact_health_report(present_health_report(report)).model_dump() for report in harness_reports
    ]
    server_payload: list[object] = [redact_health_report(present_health_report(report)).model_dump() for report in server_reports]
    return {
        "server": server_payload,
        "harness": harness_payload,
        "repair_actions": [action.model_dump(mode="json") for action in repair_actions],
    }


@router.post("/repair-actions/{action_id}/execute", response_model=RepairActionExecuteResult)
async def execute_health_repair_action(
    action_id: RepairActionId,
    request: RepairActionExecuteRequest,
) -> RepairActionExecuteResult:
    """Execute a white-listed runtime repair action.

    The endpoint intentionally accepts only known enum action IDs and delegates
    execution to the repair service. Agents and clients cannot submit arbitrary
    SQL, shell commands, or file paths.
    """

    return await execute_repair_action(action_id, request)


@router.post("/database/safe-purge")
async def safe_purge_vault() -> dict[str, object]:
    """Safe Vault Purge: Cascade-proof cleanup of chat corpora & FTS5 shadow structures.

    Unlike destructive reset_database(), this endpoint strictly preserves white-listed
    user assets:
    - Custom Agents & System Prompts
    - Model Providers & API Keys
    - User Configuration & Feature Flags
    - Channel Pairings & Authorizations

    It wipes:
    - All chats, forks, interrupted markers, and messages
    - Widget data, approvals, proactive commitments and fission records bound to a chat
    - Leaf conversation recall segments & documents
    - FTS5 shadow inverted indexes (messages_fts, conversation_recall_fts, segments_fts)
    - Consumer cursor auto-increment sequences (sqlite_sequence)
    - The pending-memory queues and memory event log (stored memories, profile attributes and rules stay)
    - LangGraph checkpoints, session grants, and the workspaces / artifacts of those chats

    Answers 409 without touching anything while a conversation has a turn in flight.
    """
    from app.services.system.vault_purge_service import SafeVaultPurgeService, VaultPurgeBusyError

    try:
        result = await SafeVaultPurgeService.purge_vault()
    except VaultPurgeBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not result.success:
        raise HTTPException(
            status_code=500,
            detail=f"Safe vault purge failed: {result.error}",
        )
    return {
        "status": "success",
        "purged_chats": result.purged_chats,
        "purged_messages": result.purged_messages,
        "purged_channel_messages": result.purged_channel_messages,
        "purged_memory_events": result.purged_memory_events,
        "checkpoint_cleared_chats": result.checkpoint_cleared_chats,
        "fts_tables_purged": result.fts_tables_purged,
        "cursors_reset": result.cursors_reset,
        "preserved_agents": result.preserved_agents,
        "preserved_api_keys": result.preserved_api_keys,
        "preserved_user_configs": result.preserved_user_configs,
        "preserved_channel_pairings": result.preserved_channel_pairings,
        "duration_ms": result.duration_ms,
    }


@router.post("/database/reset")
async def reset_database() -> dict[str, str]:
    """重置数据库端点

    用于在数据库严重损坏且降级到内存模式后，用户主动请求重置数据库。
    将删除现有的数据库文件及 WAL 文件，并重新初始化。
    """
    from pathlib import Path

    from app.config.settings import settings
    from app.database.connection import init_database
    from app.database.operations.recovery import _cleanup_wal_files
    from app.platform_utils import reset_database_engine
    from app.server.status import system_status

    try:
        # 1. 释放当前所有数据库连接
        await reset_database_engine()

        # 2. 删除物理文件
        db_path = Path(settings.database.sqlite_path)
        if db_path.exists():
            db_path.unlink()
        _cleanup_wal_files(db_path)

        # 3. 重新初始化数据库
        await init_database()

        # 4. 恢复系统状态
        system_status.database_degraded = False
        system_status.database_recovered = False

        return {"status": "success", "message": "Database has been reset successfully."}
    except Exception as e:
        logger.error("Failed to reset database: %s", e)
        raise HTTPException(status_code=500, detail="Failed to reset database") from e


@router.get("/resources")
async def resource_health_check() -> dict[str, object]:
    """Read-only resource health check (Qdrant, SQLite, Browser).

    Reports the state of each resource without repairing anything: recovery (such as restoring the
    database from a backup) only runs at startup, never from an HTTP request.

    Returns:
        Resource health status per checker
    """
    from app.core.infra.health import run_all_health_checks

    try:
        all_healthy, results = await run_all_health_checks(auto_recover=False)

        return {
            "all_healthy": all_healthy,
            "resources": [
                {
                    "name": name,
                    "status": check_result.status.value if check_result else "unknown",
                    "message": check_result.message if check_result else "No check result",
                    "details": check_result.details if check_result else None,
                    "checked_at": (check_result.checked_at.isoformat() if check_result and check_result.checked_at else None),
                }
                for name, check_result, _ in results
            ],
        }

    except Exception as exc:
        logger.error("Resource health check failed: %s", exc)
        raise HTTPException(status_code=500, detail="Resource health check failed") from exc
