"""Tests for file snapshot factory — auto-selection and caching.

Covers: create_file_snapshot_store git detection, fallback to local store,
        caching behavior, get_cached_store, _default_store_base.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import NoReturn
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.file_snapshot import FileSnapshotProtocol
from myrm_agent_harness.agent.file_snapshot.factory import (
    _default_store_base,
    _detect_git,
    create_file_snapshot_store,
    get_cached_store,
)
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import (
    ShadowGitSnapshotStore,
)


@pytest.fixture(autouse=True)
def _reset_cached_store() -> Iterator[None]:
    """Clear factory cache between tests; each test runs in its own event loop, so the lock starts fresh too."""
    import myrm_agent_harness.agent.file_snapshot.factory as factory_mod

    factory_mod._cached_store = None
    factory_mod._create_lock = asyncio.Lock()
    yield
    factory_mod._cached_store = None
    factory_mod._create_lock = asyncio.Lock()


# ------------------------------------------------------------------
# _default_store_base
# ------------------------------------------------------------------


def test_default_store_base_uses_myrm_data_dir() -> None:
    with patch.dict("os.environ", {"MYRM_DATA_DIR": "/data/myrm"}, clear=False):
        base = _default_store_base()
    assert base == Path("/data/myrm/file_snapshots")


def test_default_store_base_fallback() -> None:
    with patch.dict("os.environ", {}, clear=True):
        base = _default_store_base()
        assert base == Path.home() / ".myrm" / "file_snapshots"


# ------------------------------------------------------------------
# create_file_snapshot_store — git available
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_creates_shadow_git_when_git_available() -> None:
    with patch(
        "myrm_agent_harness.agent.file_snapshot.factory._detect_git",
        new_callable=AsyncMock,
        return_value=True,
    ):
        store = await create_file_snapshot_store()
    assert isinstance(store, ShadowGitSnapshotStore)


# ------------------------------------------------------------------
# create_file_snapshot_store — git absent
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_creates_local_store_when_git_absent() -> None:
    with patch(
        "myrm_agent_harness.agent.file_snapshot.factory._detect_git",
        new_callable=AsyncMock,
        return_value=False,
    ):
        store = await create_file_snapshot_store()
    assert isinstance(store, LocalFileSnapshotStore)


# ------------------------------------------------------------------
# _detect_git — binary missing
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_detect_git_handles_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    """create_subprocess_exec raising FileNotFoundError → git detected as absent."""

    async def raise_not_found(*args: object, **kwargs: object) -> NoReturn:
        raise FileNotFoundError("git not found")

    monkeypatch.setattr("asyncio.create_subprocess_exec", raise_not_found)
    assert await _detect_git() is False


# ------------------------------------------------------------------
# caching behavior
# ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_factory_caches_result() -> None:
    with patch(
        "myrm_agent_harness.agent.file_snapshot.factory._detect_git",
        new_callable=AsyncMock,
        return_value=True,
    ) as mock_detect:
        store1 = await create_file_snapshot_store()
        store2 = await create_file_snapshot_store()

    assert store1 is store2
    mock_detect.assert_awaited_once()


@pytest.mark.asyncio
async def test_factory_concurrent_first_callers_share_one_store() -> None:
    """Callers that arrive together on first use must not each build a store."""

    async def slow_probe() -> bool:
        await asyncio.sleep(0.05)  # the real probe spawns a process, so it yields to the event loop
        return True

    with patch(
        "myrm_agent_harness.agent.file_snapshot.factory._detect_git",
        new=AsyncMock(side_effect=slow_probe),
    ) as mock_detect:
        stores = await asyncio.gather(*(create_file_snapshot_store() for _ in range(6)))

    assert all(s is stores[0] for s in stores)
    assert get_cached_store() is stores[0]
    mock_detect.assert_awaited_once()


# ------------------------------------------------------------------
# get_cached_store
# ------------------------------------------------------------------


def test_get_cached_store_returns_none_before_init() -> None:
    assert get_cached_store() is None


@pytest.mark.asyncio
async def test_get_cached_store_returns_instance_after_init() -> None:
    with patch(
        "myrm_agent_harness.agent.file_snapshot.factory._detect_git",
        new_callable=AsyncMock,
        return_value=True,
    ):
        store = await create_file_snapshot_store()

    assert get_cached_store() is store


# ------------------------------------------------------------------
# both stores implement the protocol
# ------------------------------------------------------------------


def test_every_store_implements_the_whole_protocol(tmp_path: Path) -> None:
    assert isinstance(LocalFileSnapshotStore(storage_path=tmp_path / "local"), FileSnapshotProtocol)
    assert isinstance(ShadowGitSnapshotStore(store_path=tmp_path / "shadow"), FileSnapshotProtocol)
