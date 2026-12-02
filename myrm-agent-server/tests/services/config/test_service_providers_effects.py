"""Saving or removing the providers makes the process rebuild what it derived from them, whichever path wrote them.

The platform dedup LLM and the memory managers holding it are built from the providers config. Every writer ends in
``ConfigService.set`` or ``delete`` (the settings routes, the batch sync, the competitor key import, the import wizard's
model migration), so the rebuild is triggered there and no writer has to remember it.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import delete

from app.core.channel_bridge import config_cache
from app.core.memory.adapters import setup
from app.database.connection import get_session
from app.database.models import ConfigAuditLog, UserConfig
from app.schemas.config import ConfigChange
from app.services.config.service import VersionConflictError, config_service
from app.services.memory.extract_retry import resolve_chat_extraction_llm as platform_dedup
from app.services.migration.source import source_model_migrator, source_secrets_importer

_CLOSE_MANAGERS = "app.core.memory.adapters.setup.close_cached_memory_managers"
_DEVICE = "device-a"
_PROVIDERS: dict[str, object] = {
    "providers": [{"id": "openai", "name": "OpenAI", "apiKey": "placeholder-key-a", "isEnabled": True}]
}
_OTHER_PROVIDERS: dict[str, object] = {
    "providers": [{"id": "anthropic", "name": "Anthropic", "apiKey": "placeholder-key-b", "isEnabled": True}]
}
_OTHER_KEY: Final = "searchServices"


@pytest.fixture(autouse=True)
async def clean_state() -> AsyncIterator[None]:
    async def reset() -> None:
        async with get_session() as session:
            await session.execute(delete(ConfigAuditLog))
            await session.execute(delete(UserConfig))
            await session.commit()
        platform_dedup.invalidate_platform_dedup_llm_cache()
        setup._memory_manager_cache.clear()
        config_cache._config_cache.clear()

    await reset()
    yield
    await reset()


@dataclass(frozen=True)
class _Writer:
    """One way a providers write reaches the store, and whether it acts on a row that is already stored."""

    write: Callable[[], Awaitable[object]]
    needs_stored_row: bool = False


def _writers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, _Writer]:
    monkeypatch.setattr(source_secrets_importer, "is_local_mode", lambda: True)
    monkeypatch.setattr(source_model_migrator, "is_local_mode", lambda: True)
    competitor_root = tmp_path / "competitor"
    competitor_root.mkdir()
    (competitor_root / ".env").write_text("OPENAI_API_KEY=sk-placeholder\n", encoding="utf-8")
    default_model = {"agents": {"defaults": {"model": "anthropic/claude-opus-4-6"}}}
    return {
        "set creates the row": _Writer(lambda: config_service.set("providers", _PROVIDERS, _DEVICE)),
        "set updates the row": _Writer(
            lambda: config_service.set("providers", _PROVIDERS, _DEVICE),
            needs_stored_row=True,
        ),
        "delete": _Writer(lambda: config_service.delete("providers"), needs_stored_row=True),
        "batch sync": _Writer(
            lambda: config_service.sync([ConfigChange(key="providers", value=_PROVIDERS, timestamp=1)], _DEVICE),
        ),
        "competitor key import": _Writer(
            lambda: source_secrets_importer.import_external_source_secrets(competitor_root),
        ),
        "wizard model migration": _Writer(lambda: source_model_migrator.migrate_openclaw_default_model(default_model)),
    }


@pytest.fixture(
    params=[
        "set creates the row",
        "set updates the row",
        "delete",
        "batch sync",
        "competitor key import",
        "wizard model migration",
    ]
)
def writer(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Writer:
    return _writers(tmp_path, monkeypatch)[str(request.param)]


async def _resolve_dedup_llm(resolved: MagicMock) -> object:
    """What ``get_platform_dedup_llm`` returns when resolving it now would produce ``resolved``."""
    with patch.object(platform_dedup, "resolve_platform_dedup_llm", AsyncMock(return_value=resolved)):
        return await platform_dedup.get_platform_dedup_llm()


def _cache_a_manager() -> MagicMock:
    manager = MagicMock()
    manager.close = AsyncMock()
    setup._memory_manager_cache[("test-manager",)] = manager
    return manager


async def test_a_providers_write_rebuilds_what_was_derived_from_the_previous_providers(writer: _Writer) -> None:
    if writer.needs_stored_row:
        await config_service.set("providers", _OTHER_PROVIDERS, _DEVICE)
    old_llm, new_llm = MagicMock(name="old lite LLM"), MagicMock(name="new lite LLM")
    assert await _resolve_dedup_llm(old_llm) is old_llm
    manager = _cache_a_manager()

    await writer.write()

    manager.close.assert_awaited_once()
    assert not setup._memory_manager_cache
    assert await _resolve_dedup_llm(new_llm) is new_llm


async def test_the_old_config_is_gone_from_the_cache_before_the_managers_close() -> None:
    """A manager rebuilt the moment the old ones close must read the new config, not the 30 s copy of the old one."""
    await _resolve_dedup_llm(MagicMock(name="old lite LLM"))
    config_cache._set_cached("sandbox", MagicMock(name="configs read before the write"))
    seen: dict[str, bool] = {}

    async def observe_close() -> None:
        seen["config cache dropped"] = config_cache._get_cached("sandbox") is None
        seen["dedup LLM cleared"] = not platform_dedup._platform_dedup_llm_resolved

    with patch(_CLOSE_MANAGERS, side_effect=observe_close):
        await config_service.set("providers", _PROVIDERS, _DEVICE)

    assert seen == {"config cache dropped": True, "dedup LLM cleared": True}


async def test_another_setting_leaves_what_was_derived_from_the_providers_alone() -> None:
    old_llm = MagicMock(name="old lite LLM")
    assert await _resolve_dedup_llm(old_llm) is old_llm
    manager = _cache_a_manager()

    await config_service.set(_OTHER_KEY, {"enabled": True}, _DEVICE)
    await config_service.sync([ConfigChange(key=_OTHER_KEY, value={"enabled": False}, timestamp=1)], _DEVICE)
    assert await config_service.delete(_OTHER_KEY) is True

    manager.close.assert_not_awaited()
    assert await _resolve_dedup_llm(MagicMock(name="never resolved")) is old_llm


async def test_a_providers_save_that_stores_nothing_rebuilds_nothing() -> None:
    stale = (await config_service.set("providers", _OTHER_PROVIDERS, _DEVICE)).version
    await config_service.set("providers", _PROVIDERS, _DEVICE)
    old_llm = MagicMock(name="old lite LLM")
    assert await _resolve_dedup_llm(old_llm) is old_llm
    manager = _cache_a_manager()

    with pytest.raises(VersionConflictError):
        await config_service.set("providers", _OTHER_PROVIDERS, _DEVICE, expected_version=stale)
    await config_service.set("providers", _PROVIDERS, _DEVICE, expected_version=stale)

    manager.close.assert_not_awaited()
    assert await _resolve_dedup_llm(MagicMock(name="never resolved")) is old_llm


async def test_removing_providers_that_are_not_stored_rebuilds_nothing() -> None:
    old_llm = MagicMock(name="old lite LLM")
    assert await _resolve_dedup_llm(old_llm) is old_llm
    manager = _cache_a_manager()

    assert await config_service.delete("providers") is False

    manager.close.assert_not_awaited()
    assert await _resolve_dedup_llm(MagicMock(name="never resolved")) is old_llm


async def test_a_rebuild_that_fails_does_not_fail_the_providers_write(caplog: pytest.LogCaptureFixture) -> None:
    with patch(_CLOSE_MANAGERS, side_effect=RuntimeError("a manager would not close")), caplog.at_level(logging.WARNING):
        saved = await config_service.set("providers", _PROVIDERS, _DEVICE)
        assert await config_service.delete("providers") is True

    assert saved.value == _PROVIDERS
    assert await config_service.get("providers") is None
    failures = [record.exc_info[1] for record in caplog.records if record.exc_info]
    assert [str(failure) for failure in failures] == ["a manager would not close"] * 2
