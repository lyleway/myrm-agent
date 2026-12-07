"""Background warmup after the HTTP server is ready: every service is started, and no single failure stops the rest.

The services a warmup starts are replaced by recorders; the sequencing, the error isolation and the per-step bookkeeping of
``run_async_warmup`` and of the steps it defines are the real ones.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.server import warmup

_STARTED_BY_THE_RUN = (
    "auto_continue_interrupted_turns",
    "init_risk_rules",
    "start_approval_ttl_scheduler",
    "start_auth_alert_monitor",
    "start_auth_log_cleanup_scheduler",
    "start_cancellation_cleanup_scheduler",
    "start_context_cleanup_scheduler",
    "start_context_compaction_telemetry_dispatcher",
    "start_db_maintenance_scheduler",
    "start_idle_task_listeners",
    "start_login_session_cleanup_scheduler",
    "start_maintenance_scheduler",
    "start_memory_brief_status_telemetry_dispatcher",
    "start_memory_guardian_guard_telemetry_dispatcher",
    "start_memory_guardian_scheduler",
    "start_memory_pressure_monitor",
    "warmup_global_browser_pool",
    "init_evolution_runtime",
    "_recover_incomplete_memory_import_rollbacks",
    "_purge_retired_integration_memory",
    "_warmup_desktop_gate",
)
_ASYNC_SERVICES = (
    "app.api.notifications.router.cleanup_old_notifications",
    "app.services.agent.goals.goal_wait_orphan_recovery.release_orphaned_wait_goals",
    "app.services.plugins.orphan_cleanup.sweep_orphan_plugin_skill_records",
    "myrm_agent_harness.toolkits.retriever.bm25.preload_tokenizer",
    "app.lifecycle.task_worker.start_task_worker",
)
_SYNC_SERVICES = (
    "myrm_agent_harness.api.hooks.set_global_background_job_finish_handler",
    "app.services.agent.background_job.background_job_startup.init_background_job_store",
    "myrm_agent_harness.utils.text_utils.preheat_tiktoken",
    "app.core.skills.curator.service.get_stats_collector",
    "app.core.skills.curator.service.start_curator_background_task",
    "app.services.skills.nightly_review.service.start_nightly_review_task",
)
_WARMED = SimpleNamespace(
    success=True, collection_name="kb_docs", speedup_ratio=2.5, verify_duration_ms=1.0, warmup_duration_ms=2.5, error=None
)


class _Uow:
    """A unit of work over ``session`` (``None`` when the database is not available)."""

    def __init__(self, session: object | None) -> None:
        self.session = session

    async def __aenter__(self) -> _Uow:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _vector_store(collections: list[object] | None = None) -> MagicMock:
    store = MagicMock()
    store.list_collections = AsyncMock(return_value=["kb_docs", "chat"] if collections is None else collections)
    store.ensure_payload_indexes = AsyncMock()
    store.backfill_epoch_timestamps = AsyncMock()
    return store


@contextmanager
def _startup(
    monkeypatch: pytest.MonkeyPatch,
    *,
    missing: str | None = None,
    store: MagicMock | Exception | None = None,
    metrics: list[SimpleNamespace] | None = None,
    session: object | None = object(),
    monitor: MagicMock | None = None,
) -> Iterator[dict[str, MagicMock]]:
    """Run ``run_async_warmup`` against recorders; ``missing`` names a component that is not installed.

    The recorders are returned by the short name each service is imported under.
    """
    recorders: dict[str, MagicMock] = {}
    stand_ins: dict[str, object] = {}

    def record(target: str, recorder: MagicMock) -> None:
        recorders[target.rsplit(".", 1)[1]] = recorder
        stand_ins[target] = recorder

    for name in _STARTED_BY_THE_RUN:
        record(f"app.server.warmup.{name}", AsyncMock())
    for target in _ASYNC_SERVICES:
        record(target, AsyncMock())
    for target in _SYNC_SERVICES:
        record(target, MagicMock())
    record("app.server.warmup._ensure_context_bundle_layout", MagicMock())
    record("app.server.warmup.set_global_wakeup_handler", MagicMock())
    record("app.server.warmup.ServerWakeupHandler", MagicMock())
    record("app.services.agent.background_job.background_job_finish_handler.ServerBackgroundJobFinishHandler", MagicMock())
    record("app.lifecycle.monitors.get_memory_pressure_monitor_instance", MagicMock(return_value=monitor))
    record("app.services.agent.gateway.get_agent_gateway", MagicMock(return_value="the-gateway"))
    record("app.server.warmup.UnitOfWork", MagicMock(return_value=_Uow(session)))

    recall = MagicMock()
    recall.bootstrap_missing = AsyncMock()
    record("app.services.chat.conversation_recall_index_service.ConversationRecallIndexService", recall)

    warmer = MagicMock()
    warmer.warmup_batch_with_verification = AsyncMock(return_value=[_WARMED] if metrics is None else metrics)
    record("myrm_agent_harness.toolkits.vector.VectorStoreWarmer", MagicMock(return_value=warmer))
    recorders["warmer"] = warmer
    created = AsyncMock(side_effect=store) if isinstance(store, Exception) else AsyncMock(return_value=store or _vector_store())
    record("app.core.retriever.vector.create_default_vector_store", created)

    gc_stats = SimpleNamespace(events_deleted=3, runs_deleted=2, workspaces_deleted=1)
    kanban_gc = MagicMock()
    kanban_gc.return_value.run_gc = AsyncMock(return_value=gc_stats)
    record("app.services.kanban.gc.KanbanGCService", kanban_gc)

    with ExitStack() as stack:
        for target, stand_in in stand_ins.items():
            if target == missing:
                monkeypatch.delattr(target)
            else:
                stack.enter_context(patch(target, stand_in))
        yield recorders


def _logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the warmup logged, as ``LEVEL message`` lines."""
    return [f"{record.levelname} {record.getMessage()}" for record in caplog.records if record.name == warmup.logger.name]


async def _run_warmup(caplog: pytest.LogCaptureFixture) -> list[str]:
    with caplog.at_level(logging.INFO, logger=warmup.logger.name):
        await warmup.run_async_warmup()
    return _logged(caplog)


class TestFullRun:
    async def test_every_background_service_is_started_exactly_once(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch) as started:
            lines = await _run_warmup(caplog)

        for name in _STARTED_BY_THE_RUN:
            started[name].assert_awaited_once()
        started["cleanup_old_notifications"].assert_awaited_once()
        started["release_orphaned_wait_goals"].assert_awaited_once()
        started["sweep_orphan_plugin_skill_records"].assert_awaited_once()
        started["preload_tokenizer"].assert_awaited_once()
        started["start_task_worker"].assert_awaited_once()
        started["preheat_tiktoken"].assert_called_once_with()
        started["init_background_job_store"].assert_called_once_with()
        started["start_curator_background_task"].assert_called_once_with()
        started["start_nightly_review_task"].assert_called_once_with()
        assert lines[-1] == "INFO [Startup] Warmup completed"
        assert not [line for line in lines if line.startswith(("ERROR", "WARNING"))]

    async def test_the_handlers_for_async_completions_are_registered(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch) as started:
            await _run_warmup(caplog)

        started["set_global_wakeup_handler"].assert_called_once_with(started["ServerWakeupHandler"].return_value)
        started["set_global_background_job_finish_handler"].assert_called_once_with(
            started["ServerBackgroundJobFinishHandler"].return_value
        )

    async def test_the_gateway_follows_the_memory_pressure_monitor_when_one_runs(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monitor = MagicMock()

        with _startup(monkeypatch, monitor=monitor):
            lines = await _run_warmup(caplog)

        monitor.subscribe.assert_called_once_with("the-gateway")
        assert "INFO [Startup] AgentGateway subscribed to MemoryPressureMonitor" in lines

    async def test_the_gateway_is_left_alone_when_no_monitor_runs(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch):
            lines = await _run_warmup(caplog)

        assert not [line for line in lines if "AgentGateway subscribed" in line]


class TestRecallIndexBootstrap:
    async def test_missing_conversation_index_entries_are_built_in_the_background(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        session = object()

        with _startup(monkeypatch, session=session) as started:
            lines = await _run_warmup(caplog)

        started["ConversationRecallIndexService"].bootstrap_missing.assert_awaited_once_with(session)
        assert "INFO [Startup] Conversation recall bootstrap_missing completed" in lines

    async def test_without_a_database_session_nothing_is_built(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch, session=None) as started:
            lines = await _run_warmup(caplog)

        started["ConversationRecallIndexService"].bootstrap_missing.assert_not_awaited()
        assert lines[-1] == "INFO [Startup] Warmup completed"

    async def test_a_failed_bootstrap_is_a_warning_and_the_warmup_goes_on(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch) as started:
            started["ConversationRecallIndexService"].bootstrap_missing.side_effect = RuntimeError("index is locked")
            lines = await _run_warmup(caplog)

        assert "WARNING [Startup] Conversation recall bootstrap failed: index is locked" in lines
        started["start_maintenance_scheduler"].assert_awaited_once()
        assert lines[-1] == "INFO [Startup] Warmup completed"


class TestFailureIsolation:
    @pytest.mark.parametrize(
        ("service", "message"),
        [
            ("release_orphaned_wait_goals", "ERROR [Startup] Orphaned WAIT goal recovery failed: boom"),
            ("warmup_global_browser_pool", "ERROR [Startup] Browser pool initialization failed: boom"),
        ],
    )
    async def test_a_failed_blocking_step_is_logged_and_the_warmup_goes_on(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, service: str, message: str
    ) -> None:
        with _startup(monkeypatch) as started:
            started[service].side_effect = RuntimeError("boom")
            lines = await _run_warmup(caplog)

        assert message in lines
        started["start_maintenance_scheduler"].assert_awaited_once()
        assert lines[-1] == "INFO [Startup] Warmup completed"

    async def test_a_failed_background_task_is_reported_by_its_position_and_the_others_still_finish(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch) as started:
            started["start_auth_alert_monitor"].side_effect = RuntimeError("alert monitor failed")
            lines = await _run_warmup(caplog)

        assert "ERROR Warmup task 0 failed: alert monitor failed" in lines
        started["start_auth_log_cleanup_scheduler"].assert_awaited_once()
        started["start_curator_background_task"].assert_called_once_with()
        assert lines[-1] == "INFO [Startup] Warmup completed"

    @pytest.mark.parametrize(
        ("component", "warning"),
        [
            (
                "app.services.plugins.orphan_cleanup.sweep_orphan_plugin_skill_records",
                "WARNING Orphan plugin skill cleanup skipped in warmup:",
            ),
            ("myrm_agent_harness.toolkits.retriever.bm25.preload_tokenizer", "WARNING Tokenizer preload skipped in warmup:"),
            ("myrm_agent_harness.utils.text_utils.preheat_tiktoken", "WARNING tiktoken preheat skipped in warmup:"),
            ("app.core.retriever.vector.create_default_vector_store", "WARNING Vector store warmup skipped in warmup:"),
            ("app.lifecycle.task_worker.start_task_worker", "WARNING Task worker startup skipped in warmup:"),
            (
                "app.core.skills.curator.service.start_curator_background_task",
                "WARNING [Startup] Curator background task failed to start:",
            ),
            (
                "app.services.skills.nightly_review.service.start_nightly_review_task",
                "WARNING [Startup] Nightly review task failed to start:",
            ),
        ],
    )
    async def test_a_component_that_is_not_installed_is_skipped_with_a_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, component: str, warning: str
    ) -> None:
        with _startup(monkeypatch, missing=component):
            lines = await _run_warmup(caplog)

        assert [line for line in lines if line.startswith(warning)]
        assert lines[-1] == "INFO [Startup] Warmup completed"


class TestVectorStoreWarmup:
    async def test_knowledge_base_collections_are_warmed_in_one_verified_batch(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch, store=_vector_store(["kb_docs", "chat", 7])) as started:
            lines = await _run_warmup(caplog)

        started["warmer"].warmup_batch_with_verification.assert_awaited_once_with([("kb_docs", 1536)])
        assert "INFO [Startup] Warmed up collection 'kb_docs': warmup=2.50ms, verify=1.00ms, speedup=2.5x" in lines

    async def test_every_collection_gets_its_maintenance_and_one_failure_spares_the_rest(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = _vector_store(["kb_docs", "chat"])
        store.ensure_payload_indexes.side_effect = [None, RuntimeError("index busy")]

        with _startup(monkeypatch, store=store):
            lines = await _run_warmup(caplog)

        assert [call.args[0] for call in store.ensure_payload_indexes.await_args_list] == ["kb_docs", "chat"]
        assert [call.args[0] for call in store.backfill_epoch_timestamps.await_args_list] == ["kb_docs", "chat"]
        assert "WARNING [Startup] Payload index creation failed for chat: index busy" in lines

    async def test_a_store_without_maintenance_hooks_is_only_warmed(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = MagicMock(spec=["list_collections"])
        store.list_collections = AsyncMock(return_value=["kb_docs"])

        with _startup(monkeypatch, store=store) as started:
            lines = await _run_warmup(caplog)

        started["warmer"].warmup_batch_with_verification.assert_awaited_once()
        assert not [line for line in lines if line.startswith(("ERROR", "WARNING"))]

    @pytest.mark.parametrize(
        ("metric", "line"),
        [
            (
                SimpleNamespace(
                    success=True, collection_name="kb_docs", speedup_ratio=None, verify_duration_ms=None, warmup_duration_ms=4.0
                ),
                "INFO [Startup] Warmed up collection 'kb_docs' in 4.00ms",
            ),
            (
                SimpleNamespace(
                    success=False,
                    collection_name="kb_docs",
                    speedup_ratio=None,
                    verify_duration_ms=None,
                    warmup_duration_ms=0.0,
                    error="collection is missing",
                ),
                "WARNING [Startup] Failed to warm up collection 'kb_docs': collection is missing",
            ),
        ],
    )
    async def test_each_collections_outcome_is_reported_in_its_own_terms(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, metric: SimpleNamespace, line: str
    ) -> None:
        with _startup(monkeypatch, metrics=[metric]):
            lines = await _run_warmup(caplog)

        assert line in lines

    async def test_without_knowledge_base_collections_nothing_is_warmed(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch, store=_vector_store(["chat"])) as started:
            lines = await _run_warmup(caplog)

        started["warmer"].warmup_batch_with_verification.assert_not_awaited()
        assert "INFO [Startup] No vector store collections found, skipping warmup" in lines

    async def test_a_store_that_cannot_be_opened_is_a_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch, store=RuntimeError("disk is full")):
            lines = await _run_warmup(caplog)

        assert "WARNING [Startup] Vector store warmup failed: disk is full" in lines
        assert lines[-1] == "INFO [Startup] Warmup completed"


class TestKanbanGc:
    async def test_the_cleanup_of_the_time_offline_is_reported(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch):
            lines = await _run_warmup(caplog)

        assert "INFO [Startup] Kanban GC: 3 events, 2 runs, 1 workspaces cleaned" in lines

    async def test_a_cleanup_that_found_nothing_is_not_reported(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _startup(monkeypatch) as started:
            started["KanbanGCService"].return_value.run_gc.return_value = SimpleNamespace(
                events_deleted=0, runs_deleted=0, workspaces_deleted=0
            )
            lines = await _run_warmup(caplog)

        assert not [line for line in lines if "Kanban GC" in line]

    async def test_a_failed_cleanup_is_a_warning(self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
        with _startup(monkeypatch) as started:
            started["KanbanGCService"].return_value.run_gc.side_effect = RuntimeError("gc is locked")
            lines = await _run_warmup(caplog)

        assert "WARNING [Startup] Kanban GC warmup failed: gc is locked" in lines


class TestContextBundleLayout:
    def test_a_ready_manifest_is_reported_with_its_bundle(self, caplog: pytest.LogCaptureFixture) -> None:
        service = MagicMock()
        service.return_value.apply_migration.return_value = SimpleNamespace(manifest_exists=True, bundle_id="bundle-1")

        with (
            patch("app.services.context.context_bundle_service.ContextBundleService", service),
            caplog.at_level(logging.INFO, logger=warmup.logger.name),
        ):
            warmup._ensure_context_bundle_layout()

        assert _logged(caplog) == ["INFO [Startup] Context bundle manifest ready (bundle_id=bundle-1)"]

    def test_a_layout_without_a_manifest_says_nothing(self, caplog: pytest.LogCaptureFixture) -> None:
        service = MagicMock()
        service.return_value.apply_migration.return_value = SimpleNamespace(manifest_exists=False, bundle_id=None)

        with (
            patch("app.services.context.context_bundle_service.ContextBundleService", service),
            caplog.at_level(logging.INFO, logger=warmup.logger.name),
        ):
            warmup._ensure_context_bundle_layout()

        assert _logged(caplog) == []

    def test_a_failed_migration_is_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        service = MagicMock()
        service.return_value.apply_migration.side_effect = OSError("read-only file system")

        with (
            patch("app.services.context.context_bundle_service.ContextBundleService", service),
            caplog.at_level(logging.INFO, logger=warmup.logger.name),
        ):
            warmup._ensure_context_bundle_layout()

        assert _logged(caplog) == ["WARNING [Startup] Context bundle layout init failed: read-only file system"]


class TestDesktopGate:
    async def test_the_trust_store_is_scanned_once_at_startup(self, caplog: pytest.LogCaptureFixture) -> None:
        scan = MagicMock(return_value=[])

        with (
            patch("app.ai_agents.desktop_control.trust_store.list_trusted_desktop_apps", scan),
            caplog.at_level(logging.INFO, logger=warmup.logger.name),
        ):
            await warmup._warmup_desktop_gate()

        scan.assert_called_once_with(workspace_root=None)
        assert _logged(caplog) == ["INFO [Startup] Desktop control gate warmed up"]

    async def test_a_failed_scan_is_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        scan = MagicMock(side_effect=RuntimeError("trust store is corrupt"))

        with (
            patch("app.ai_agents.desktop_control.trust_store.list_trusted_desktop_apps", scan),
            caplog.at_level(logging.INFO, logger=warmup.logger.name),
        ):
            await warmup._warmup_desktop_gate()

        assert _logged(caplog) == ["WARNING [Startup] Desktop gate warmup failed (non-critical): trust store is corrupt"]
