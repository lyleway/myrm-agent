"""Background warmup tasks after HTTP server is ready.

[INPUT]
- app.lifecycle (POS: 应用生命周期编排)
- app.services.agent.wakeup_handler (POS: 异步子代理唤醒处理器)
- app.database.repositories.uow::UnitOfWork (POS: Unit of Work 事务层)
- app.services.memory.imports.retired_integration_memory_purge::purge_retired_integration_memory (POS: Startup data hygiene，清除已下线的集成记忆同步留下的向量集合与图库文件)
- myrm_agent_harness.utils.text_utils::preheat_tiktoken (POS: Text processing utilities)

[OUTPUT]
- run_async_warmup: 执行后台预热任务（调度器、浏览器池、批量恢复、记忆回滚恢复、已下线集成记忆数据清除、分词器等）

[POS]
后台预热引擎。HTTP 就绪后在后台异步执行非阻塞预热任务，减少启动延迟。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable

from myrm_agent_harness.utils.runtime.wakeup_registry import set_global_wakeup_handler

from app.database.repositories.uow import UnitOfWork
from app.lifecycle import (
    auto_continue_interrupted_turns,
    init_risk_rules,
    start_approval_ttl_scheduler,
    start_auth_alert_monitor,
    start_auth_log_cleanup_scheduler,
    start_cancellation_cleanup_scheduler,
    start_context_cleanup_scheduler,
    start_context_compaction_telemetry_dispatcher,
    start_db_maintenance_scheduler,
    start_idle_task_listeners,
    start_login_session_cleanup_scheduler,
    start_maintenance_scheduler,
    start_memory_brief_status_telemetry_dispatcher,
    start_memory_guardian_guard_telemetry_dispatcher,
    start_memory_guardian_scheduler,
    start_memory_pressure_monitor,
    start_outbound_followup_scheduler,
    warmup_global_browser_pool,
)
from app.services.agent.wakeup_handler import ServerWakeupHandler

logger = logging.getLogger(__name__)


async def init_evolution_runtime() -> None:
    """Deferred import of the evolution runtime initializer for warmup and its test seam."""
    from app.services.agent.evolution.evolution_runtime import init_evolution_runtime as _init

    await _init()


async def _purge_retired_integration_memory() -> None:
    """Drop the stores the retired integration-memory sync left on disk; a no-op once they are gone."""
    try:
        from app.services.memory.imports.retired_integration_memory_purge import (
            purge_retired_integration_memory,
        )

        await purge_retired_integration_memory()
    except Exception as exc:
        logger.warning("[Startup] Retired integration memory purge failed (non-critical): %s", exc)


async def _recover_incomplete_memory_import_rollbacks() -> None:
    """Resume memory import rollbacks that were journaled before interruption."""

    from app.core.memory.adapters.setup import (
        create_memory_manager,
        resolve_context_binding,
    )
    from app.platform_utils import get_session_factory
    from app.services.agent.platform_config import load_platform_embedding_config
    from app.services.memory.imports.import_sessions import MemoryImportSessionService

    try:
        embedding_cfg = await load_platform_embedding_config()
    except Exception as exc:
        logger.warning("[Startup] Memory import rollback recovery skipped: %s", exc)
        return

    manager = await create_memory_manager(
        resolve_context_binding(
            namespaces=None,
            agent_id=None,
            channel_id=None,
            conversation_id=None,
            task_id=None,
        ),
        embedding_cfg,
        approval_required=False,
    )
    factory = get_session_factory()
    async with factory() as session:
        recovered = await MemoryImportSessionService(session).recover_incomplete_rollbacks(manager)
    if recovered:
        logger.info("[Startup] Recovered %d incomplete memory import rollbacks", recovered)


def _ensure_context_bundle_layout() -> None:
    """Initialize context bundle manifest and scene directories when missing."""

    from app.services.context.context_bundle_service import ContextBundleService

    try:
        report = ContextBundleService().apply_migration()
        if report.manifest_exists:
            logger.info(
                "[Startup] Context bundle manifest ready (bundle_id=%s)",
                report.bundle_id,
            )
    except Exception as exc:
        logger.warning("[Startup] Context bundle layout init failed: %s", exc)


async def _warmup_desktop_gate() -> None:
    """Pre-import desktop gate and warm its trust-store scan.

    Importing app.ai_agents.desktop_control.gate pulls in the harness
    computer_use stack (~seconds of cold import time) and the first
    /webui/desktop/trust/apps request also pays the harness trust-store
    scan. Consuming both during startup keeps the first real request fast.
    """
    try:
        from app.ai_agents.desktop_control.trust_store import list_trusted_desktop_apps

        await asyncio.to_thread(list_trusted_desktop_apps, workspace_root=None)
        logger.info("[Startup] Desktop control gate warmed up")
    except Exception as exc:
        logger.warning("[Startup] Desktop gate warmup failed (non-critical): %s", exc)


async def run_async_warmup() -> None:
    """Background warmup tasks after HTTP server is ready.

    These tasks are moved to background to reduce HTTP startup latency.
    Tasks include: schedulers (auth/cleanup/maintenance), browser pool, tokenizer preload, etc.
    """
    warmup_tasks: list[Awaitable[object]] = []

    _ensure_context_bundle_layout()

    async def _bootstrap_conversation_recall_index() -> None:
        from app.services.chat.conversation_recall_index_service import (
            ConversationRecallIndexService,
        )

        try:
            async with UnitOfWork() as uow:
                session = uow.session
                if session is None:
                    return
                await ConversationRecallIndexService.bootstrap_missing(session)
            logger.info("[Startup] Conversation recall bootstrap_missing completed")
        except Exception as exc:
            logger.warning("[Startup] Conversation recall bootstrap failed: %s", exc)

    await _bootstrap_conversation_recall_index()

    await start_memory_pressure_monitor()

    from app.lifecycle.monitors import get_memory_pressure_monitor_instance
    from app.services.agent.gateway import get_agent_gateway

    monitor = get_memory_pressure_monitor_instance()
    if monitor is not None:
        monitor.subscribe(get_agent_gateway())
        logger.info("[Startup] AgentGateway subscribed to MemoryPressureMonitor")

    from app.api.notifications.router import cleanup_old_notifications

    warmup_tasks.extend(
        [
            start_auth_alert_monitor(),
            start_auth_log_cleanup_scheduler(),
            start_context_compaction_telemetry_dispatcher(),
            start_memory_brief_status_telemetry_dispatcher(),
            start_memory_guardian_guard_telemetry_dispatcher(),
            start_context_cleanup_scheduler(),
            start_db_maintenance_scheduler(),
            start_login_session_cleanup_scheduler(),
            start_maintenance_scheduler(),
            start_approval_ttl_scheduler(),
            start_outbound_followup_scheduler(),
            start_cancellation_cleanup_scheduler(),
            start_memory_guardian_scheduler(),
            start_idle_task_listeners(),
            init_evolution_runtime(),
            auto_continue_interrupted_turns(),
            cleanup_old_notifications(),
        ]
    )

    set_global_wakeup_handler(ServerWakeupHandler())
    logger.info("[Startup] ServerWakeupHandler registered for async subagent completions")

    from myrm_agent_harness.api.hooks import set_global_background_job_finish_handler

    from app.services.agent.background_job.background_job_finish_handler import (
        ServerBackgroundJobFinishHandler,
    )
    from app.services.agent.background_job.background_job_startup import (
        init_background_job_store,
    )

    init_background_job_store()
    set_global_background_job_finish_handler(ServerBackgroundJobFinishHandler())
    logger.info("[Startup] ServerBackgroundJobFinishHandler registered for background bash jobs")

    try:
        from app.services.agent.goals.goal_wait_orphan_recovery import (
            release_orphaned_wait_goals,
        )

        await release_orphaned_wait_goals()
    except Exception as exc:
        logger.error("[Startup] Orphaned WAIT goal recovery failed: %s", exc, exc_info=True)

    try:
        await warmup_global_browser_pool()
    except Exception as exc:
        logger.error("[Startup] Browser pool initialization failed: %s", exc, exc_info=True)

    warmup_tasks.append(_recover_incomplete_memory_import_rollbacks())

    try:
        from app.services.plugins.orphan_cleanup import sweep_orphan_plugin_skill_records

        warmup_tasks.append(sweep_orphan_plugin_skill_records())
    except Exception as e:
        logger.warning("Orphan plugin skill cleanup skipped in warmup: %s", e)

    try:
        from myrm_agent_harness.toolkits.retriever.bm25 import preload_tokenizer

        async def _preload_tokenizer() -> None:
            await preload_tokenizer()
            logger.info("Tokenizer preloaded")

        warmup_tasks.append(_preload_tokenizer())
    except Exception as e:
        logger.warning("Tokenizer preload skipped in warmup: %s", e)

    try:
        from myrm_agent_harness.utils.text_utils import preheat_tiktoken

        async def _preheat_tiktoken() -> None:
            await asyncio.to_thread(preheat_tiktoken)

        warmup_tasks.append(_preheat_tiktoken())
    except Exception as e:
        logger.warning("tiktoken preheat skipped in warmup: %s", e)

    warmup_tasks.append(init_risk_rules())

    try:
        from myrm_agent_harness.toolkits.vector import VectorStoreWarmer

        from app.core.retriever.vector import create_default_vector_store

        async def _warmup_vector_store() -> None:
            try:
                store = await create_default_vector_store()

                warmer = VectorStoreWarmer(store)
                all_collections = await store.list_collections()

                # Optional per-collection maintenance that only some vector stores implement.
                for hook_name, failure_label in (
                    ("ensure_payload_indexes", "Payload index creation"),
                    ("backfill_epoch_timestamps", "Epoch timestamp backfill"),
                ):
                    maintenance = getattr(store, hook_name, None)
                    if maintenance is None:
                        continue
                    for coll in all_collections:
                        try:
                            await maintenance(coll)
                        except Exception as maintenance_err:
                            logger.warning("[Startup] %s failed for %s: %s", failure_label, coll, maintenance_err)

                kb_collections = [(coll, 1536) for coll in all_collections if isinstance(coll, str) and coll.startswith("kb_")]

                if kb_collections:
                    metrics_list = await warmer.warmup_batch_with_verification(kb_collections)
                    for m in metrics_list:
                        if m.success:
                            if m.speedup_ratio and m.verify_duration_ms:
                                logger.info(
                                    f"[Startup] Warmed up collection '{m.collection_name}': "
                                    f"warmup={m.warmup_duration_ms:.2f}ms, "
                                    f"verify={m.verify_duration_ms:.2f}ms, "
                                    f"speedup={m.speedup_ratio:.1f}x"
                                )
                            else:
                                logger.info(
                                    f"[Startup] Warmed up collection '{m.collection_name}' in {m.warmup_duration_ms:.2f}ms"
                                )
                        else:
                            logger.warning(f"[Startup] Failed to warm up collection '{m.collection_name}': {m.error}")
                else:
                    logger.info("[Startup] No vector store collections found, skipping warmup")
            except Exception as e:
                logger.warning(f"[Startup] Vector store warmup failed: {e}")

        warmup_tasks.append(_warmup_vector_store())
    except Exception as e:
        logger.warning("Vector store warmup skipped in warmup: %s", e)

    try:
        from app.lifecycle.task_worker import start_task_worker

        warmup_tasks.append(start_task_worker())
    except Exception as e:
        logger.warning("Task worker startup skipped in warmup: %s", e)

    async def _kanban_gc_warmup() -> None:
        """Run initial kanban GC to clean up data accumulated while offline."""
        try:
            from app.services.kanban.gc import KanbanGCService

            stats = await KanbanGCService().run_gc()
            if stats.events_deleted or stats.runs_deleted or stats.workspaces_deleted:
                logger.info(
                    "[Startup] Kanban GC: %d events, %d runs, %d workspaces cleaned",
                    stats.events_deleted,
                    stats.runs_deleted,
                    stats.workspaces_deleted,
                )
        except Exception as exc:
            logger.warning("[Startup] Kanban GC warmup failed: %s", exc)

    warmup_tasks.append(_kanban_gc_warmup())
    warmup_tasks.append(_purge_retired_integration_memory())
    warmup_tasks.append(_warmup_desktop_gate())

    results = await asyncio.gather(*warmup_tasks, return_exceptions=True)

    for i, result in enumerate(results):
        if isinstance(result, Exception):
            logger.error(f"Warmup task {i} failed: {result}", exc_info=result)

    try:
        from app.core.skills.curator.service import (
            get_stats_collector,
            start_curator_background_task,
        )

        get_stats_collector()  # inject shared collector into harness usage_recorder
        start_curator_background_task()
    except Exception as e:
        logger.warning("[Startup] Curator background task failed to start: %s", e)

    try:
        from app.services.skills.nightly_review.service import start_nightly_review_task

        start_nightly_review_task()
    except Exception as e:
        logger.warning("[Startup] Nightly review task failed to start: %s", e)

    logger.info("[Startup] Warmup completed")
