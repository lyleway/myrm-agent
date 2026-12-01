"""A providers write inside the confirm handler leaves the post-import diagnostic a live memory manager.

The wizard's model migration saves the providers while the confirm handler runs, and a providers save closes the cached
memory managers so the next request builds one on the new config. The manager that took the import is closed by the time
the diagnostic runs, so the diagnostic has to work on one acquired after the lanes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.memory.adapters import setup
from app.database.connection import get_session
from app.database.models import ConfigAuditLog, UserConfig
from app.schemas.memory.archive import MemoryImportConfirmRequest, MemoryImportReadiness
from app.services.config.service import config_service
from app.services.memory.extract_retry import resolve_chat_extraction_llm as platform_dedup
from app.services.memory.imports.import_sessions import MemoryImportSessionService
from app.services.memory.operations.crud.import_flows.confirm_flow import confirm_import_memories
from app.services.memory.operations.crud.import_flows.instruction_lane import InstructionLaneOutcome
from app.services.migration.source.source_migration_types import InstructionApplyResult
from tests.services.memory.import_flows.support import session_context
from tests.services.memory.test_import_sessions import _FakeMemoryManager

_FLOW = "app.services.memory.operations.crud.import_flows.confirm_flow"
_ACQUIRE_MANAGER = "app.services.migration.memory_import_binding.create_global_import_memory_manager"
_CACHE_KEY = ("import-manager",)


class _CachedManager(_FakeMemoryManager):
    """A manager that, once the cache closed it, stays closed."""

    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _ManagerCache:
    """What ``create_memory_manager`` does with the process cache: serve the live manager, build one after a close."""

    def __init__(self) -> None:
        self.built: list[_CachedManager] = []

    async def acquire(self) -> _CachedManager:
        cached = setup._memory_manager_cache.get(_CACHE_KEY)
        if isinstance(cached, _CachedManager) and not cached.closed:
            return cached
        manager = _CachedManager()
        setup._memory_manager_cache[_CACHE_KEY] = manager
        self.built.append(manager)
        return manager


@pytest.fixture(autouse=True)
async def clean_state() -> AsyncIterator[None]:
    async def reset() -> None:
        async with get_session() as session:
            await session.execute(delete(ConfigAuditLog))
            await session.execute(delete(UserConfig))
            await session.commit()
        platform_dedup.invalidate_platform_dedup_llm_cache()
        setup._memory_manager_cache.clear()

    await reset()
    yield
    await reset()


@pytest.mark.asyncio
async def test_the_diagnostic_runs_on_a_live_manager_after_the_model_migration_saved_the_providers(
    db_session: AsyncSession,
) -> None:
    dry_run_id, _preview, _hash, _expires = await MemoryImportSessionService(db_session).create_dry_run(
        {"data": {"semantic": [{"content": "The wizard saves providers mid-import.", "metadata": {}}]}},
        "native_json",
        session_metadata={
            "instruction_plan": {"competitor": "hermes", "agent_persona": "Be terse."},
            "migration_options": {"target_agent_id": "agent-1"},
        },
    )
    applied = InstructionApplyResult(
        target_agent_id="agent-1",
        agent_created=False,
        global_instructions_updated=True,
        workspace_rules_written=0,
    )

    async def migrate_models(*_args: object, **_kwargs: object) -> InstructionLaneOutcome:
        await config_service.set("providers", {"providers": [{"id": "openai", "isEnabled": True}]}, "migration-device")
        return InstructionLaneOutcome(result=applied, mcp_imported_disabled_count=0)

    cache = _ManagerCache()
    command_center, diagnostics = Mock(), Mock()
    command_center.return_value.build_snapshot = AsyncMock(
        return_value=SimpleNamespace(health=SimpleNamespace(cache_status="ok"), runtime=object()),
    )
    diagnostics.return_value.run_diagnostics = AsyncMock(
        return_value=SimpleNamespace(id="diagnostic-1", status="passed", failed_count=0),
    )

    with (
        patch(f"{_FLOW}.get_session", session_context(db_session)),
        patch(_ACQUIRE_MANAGER, side_effect=cache.acquire),
        patch(f"{_FLOW}.apply_instruction_lane", side_effect=migrate_models),
        patch(f"{_FLOW}.build_readiness", AsyncMock(return_value=MemoryImportReadiness(status="ready"))),
        patch(f"{_FLOW}.persist_readiness", AsyncMock()),
        patch(f"{_FLOW}.external_source_providers_configured", AsyncMock(return_value=True)),
        patch("app.services.memory.command_center.command_center.MemoryCommandCenterService", command_center),
        patch("app.services.memory.diagnostics.diagnostics.MemoryDiagnosticsService", diagnostics),
    ):
        response = await confirm_import_memories(
            MemoryImportConfirmRequest(dry_run_id=dry_run_id, apply_instructions=True, import_sessions=False),
        )

    assert len(cache.built) == 2, "the diagnostic must acquire a manager of its own once the lanes ran"
    imported_with, diagnosed_with = cache.built
    assert imported_with.closed is True
    assert diagnosed_with.closed is False
    command_center.assert_called_once_with(db_session, diagnosed_with)
    diagnostics.assert_called_once_with(db_session, diagnosed_with)
    assert response.diagnostic_status == "passed"
