"""Architecture test: remote-access E2EE modules live in a dedicated subpackage."""

from __future__ import annotations

from pathlib import Path

import pytest

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_REMOTE_ACCESS_ROOT = _SERVER_ROOT / "app" / "remote_access"
_E2EE_PACKAGE = _REMOTE_ACCESS_ROOT / "e2ee"

_REQUIRED_MODULE_FILES = (
    "__init__.py",
    "_ARCH.md",
    "crypto.py",
    "noise.py",
    "frames.py",
    "keystore.py",
    "session.py",
    "sealed_response.py",
)

_FORBIDDEN_LEGACY_FLAT_FILES = (
    "e2ee_crypto.py",
    "e2ee_keystore.py",
    "e2ee_session.py",
    "e2ee_response.py",
    "e2ee_sse.py",
)

# Sealing is the middleware's job for every response; a route or a stream wrapper that seals by itself would be a
# second, partial way to do it, and the one a new route forgets to call.
_FORBIDDEN_PER_ROUTE_SEALING_FILES = ("response.py", "sse.py")


def test_e2ee_subpackage_layout() -> None:
    assert _E2EE_PACKAGE.is_dir(), f"Missing {_E2EE_PACKAGE}. See app/remote_access/e2ee/_ARCH.md."
    for filename in _REQUIRED_MODULE_FILES:
        path = _E2EE_PACKAGE / filename
        assert path.is_file(), f"Missing required e2ee module file: {path}"


@pytest.mark.parametrize("legacy_filename", _FORBIDDEN_LEGACY_FLAT_FILES)
def test_e2ee_legacy_flat_files_removed(legacy_filename: str) -> None:
    legacy_path = _REMOTE_ACCESS_ROOT / legacy_filename
    assert not legacy_path.exists(), (
        f"Legacy flat E2EE file must not reappear: {legacy_path}. Use app/remote_access/e2ee/ instead."
    )


@pytest.mark.parametrize("filename", _FORBIDDEN_PER_ROUTE_SEALING_FILES)
def test_e2ee_has_no_per_route_response_sealing(filename: str) -> None:
    assert not (_E2EE_PACKAGE / filename).exists(), (
        f"{filename} must not reappear: responses are sealed by E2EEMiddleware via sealed_response.py, not by routes."
    )


def test_no_route_seals_its_own_response() -> None:
    offenders = [
        str(path.relative_to(_SERVER_ROOT))
        for path in (_SERVER_ROOT / "app" / "api").rglob("*.py")
        if "e2ee_success_response" in path.read_text(encoding="utf-8") or "encrypt_sse_stream" in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"Routes must return plain responses; E2EEMiddleware seals them: {offenders}"


def test_e2ee_public_exports() -> None:
    from app.remote_access.e2ee import (
        E2EESession,
        SealedResponse,
        generate_keypair,
        get_e2ee_session_store,
        load_or_create_daemon_keypair,
    )

    assert E2EESession is not None
    assert SealedResponse is not None
    assert generate_keypair is not None
    assert get_e2ee_session_store is not None
    assert load_or_create_daemon_keypair is not None
