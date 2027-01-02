"""Service-mode exit-code policy: transient errors exit 1, explicit permanent errors use the platform code."""

from __future__ import annotations

import pytest

from app.startup.uvicorn_runner import _service_failure_exit_code


def test_transient_exceptions_exit_nonzero_even_in_service_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MYRM_SERVICE_LAUNCHD", raising=False)
    assert _service_failure_exit_code(RuntimeError("transient"), service_mode=True) == 1
    assert _service_failure_exit_code(RuntimeError("normal"), service_mode=False) == 1


def test_missing_dependency_is_permanent_on_systemd_and_clean_stop_on_launchd(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MYRM_SERVICE_LAUNCHD", raising=False)
    assert _service_failure_exit_code(ImportError("missing package"), service_mode=True) == 78
    monkeypatch.setenv("MYRM_SERVICE_LAUNCHD", "1")
    assert _service_failure_exit_code(ImportError("missing package"), service_mode=True) == 0


def test_uvicorn_startup_system_exit_is_permanent_but_clean_zero_is_not_remapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MYRM_SERVICE_LAUNCHD", raising=False)
    assert _service_failure_exit_code(SystemExit(3), service_mode=True) == 78
    assert _service_failure_exit_code(SystemExit(0), service_mode=True) == 0
    assert _service_failure_exit_code(SystemExit(3), service_mode=False) == 1
