"""Changes to one vault directory never interleave, whichever handle or process makes them.

A write-back of a live session judges the deletion record, then writes. A deletion from another process must not
slip in between those two steps and be overwritten: the vault's in-process lock cannot see other processes, so the
backend's directory lock has to exclude them.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends import FileVaultBackend, file_backend

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the cross-process vault lock uses POSIX flock")

_DOMAIN = "example.com"
_LIVE = {"cookies": [{"name": "sid", "value": "live", "domain": _DOMAIN, "path": "/"}], "origins": []}
_RELOGIN = {"cookies": [{"name": "sid", "value": "relogin", "domain": _DOMAIN, "path": "/"}], "origins": []}
_WAIT_S = 5


async def _hold(backend: FileVaultBackend) -> None:
    async with backend.locked():
        return


async def test_a_second_handle_waits_while_the_first_holds_the_lock(tmp_path: Path) -> None:
    holder, waiter = FileVaultBackend(tmp_path), FileVaultBackend(tmp_path)

    async with holder.locked():
        # A cancelled waiter holds nothing, so the lock is free again as soon as the holder lets go.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(_hold(waiter), timeout=0.1)
        assert await holder.list_all() == []

    await asyncio.wait_for(_hold(waiter), timeout=_WAIT_S)


async def test_a_failing_holder_releases_the_lock(tmp_path: Path) -> None:
    holder, waiter = FileVaultBackend(tmp_path), FileVaultBackend(tmp_path)

    with pytest.raises(RuntimeError, match="boom"):
        async with holder.locked():
            raise RuntimeError("boom")

    await asyncio.wait_for(_hold(waiter), timeout=_WAIT_S)


async def test_a_stuck_holder_fails_the_waiter_instead_of_hanging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_backend, "_LOCK_TIMEOUT_S", 0.05)
    holder, waiter = FileVaultBackend(tmp_path), FileVaultBackend(tmp_path)

    async with holder.locked():
        with pytest.raises(TimeoutError, match="session vault lock"):
            await asyncio.wait_for(_hold(waiter), timeout=_WAIT_S)


async def test_a_deletion_waits_for_a_write_back_in_flight_in_another_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = os.urandom(32)
    writer_backend = FileVaultBackend(tmp_path)
    writer = SessionVault(writer_backend, key)
    deleter = SessionVault(FileVaultBackend(tmp_path), key)
    assert await writer.save(_DOMAIN, _LIVE)

    judged = asyncio.Event()
    release = asyncio.Event()
    judge = writer_backend.is_deleted

    async def judge_then_pause(domain: str) -> bool:
        deleted = await judge(domain)
        judged.set()
        await release.wait()
        return deleted

    monkeypatch.setattr(writer_backend, "is_deleted", judge_then_pause)
    write_back = asyncio.create_task(writer.save(_DOMAIN, _RELOGIN, unless_deleted=True))
    await asyncio.wait_for(judged.wait(), timeout=_WAIT_S)

    deletion = asyncio.create_task(deleter.delete(_DOMAIN))
    await asyncio.sleep(0.05)  # the deletion is now queued behind the write-back
    release.set()

    assert await asyncio.wait_for(write_back, timeout=_WAIT_S) is True
    assert await asyncio.wait_for(deletion, timeout=_WAIT_S) is True
    assert await writer.load(_DOMAIN) is None
