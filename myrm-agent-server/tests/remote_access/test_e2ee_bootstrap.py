"""Unit tests for E2EE bootstrap path authorization."""

from __future__ import annotations

from app.remote_access.mobile_gate import E2EE_HANDSHAKE_PATH, is_e2ee_bootstrap_path


def test_e2ee_bootstrap_paths() -> None:
    assert is_e2ee_bootstrap_path(E2EE_HANDSHAKE_PATH)
    assert not is_e2ee_bootstrap_path("/api/v1/remote-access/e2ee/public-key")
    assert not is_e2ee_bootstrap_path("/api/v1/remote-access/mobile/sessions")
