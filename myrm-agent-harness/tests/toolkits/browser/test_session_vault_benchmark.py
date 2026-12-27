"""Performance checks for SessionVault: cipher reuse and concurrent expired-session cleanup."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends import FileVaultBackend


@pytest.fixture
def backend(tmp_path: Path) -> FileVaultBackend:
    """Create FileVaultBackend for testing."""
    return FileVaultBackend(tmp_path)


@pytest.fixture
def vault_key() -> bytes:
    """Create test vault key."""
    return os.urandom(32)


@pytest.mark.asyncio
async def test_aesgcm_caching_verification(backend: FileVaultBackend, vault_key: bytes) -> None:
    """Verify AESGCM instance caching works correctly.

    Evidence: Same cipher instance is reused across multiple operations.
    """
    vault = SessionVault(backend, vault_key)
    session = {"cookies": [{"name": "test", "value": "x" * 1000}]}

    await vault.save("domain1.com", session)
    cipher1 = vault._cipher

    await vault.save("domain2.com", session)
    cipher2 = vault._cipher

    assert cipher1 is not None
    assert cipher1 is cipher2


@pytest.mark.benchmark
@pytest.mark.asyncio
async def test_cleanup_concurrent_performance(backend: FileVaultBackend, vault_key: bytes) -> None:
    """Benchmark: 100 expired sessions are swept in under 5 seconds."""
    vault = SessionVault(backend, vault_key)

    # Create 100 expired sessions
    session = {"cookies": [{"name": "test", "value": "data"}]}
    for i in range(100):
        await vault.save(f"domain{i}.com", session, ttl_days=-1)

    start = time.perf_counter()
    removed = await vault.cleanup_expired()
    elapsed = time.perf_counter() - start

    assert removed == 100
    assert elapsed < 5.0, f"Cleanup took {elapsed:.2f}s, should be <5s for 100 sessions"
