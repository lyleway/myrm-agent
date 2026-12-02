"""Where the frontend listens is told by whoever started it: the desktop shell through the environment, the WebUI launcher
once the frontend is up. A process that was started by neither does not know, and says so instead of guessing 3000.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.core.infra import frontend_port as frontend_port_module
from app.core.infra.frontend_port import (
    DESKTOP_FRONTEND_PORT_ENV,
    desktop_frontend_port,
    frontend_port,
    register_frontend_launcher,
)


@dataclass
class _Launcher:
    port: int


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DESKTOP_FRONTEND_PORT_ENV, raising=False)
    monkeypatch.setattr(frontend_port_module, "_launcher", None)


def test_a_process_nobody_told_does_not_know() -> None:
    assert frontend_port() is None


def test_the_desktop_shell_tells_through_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, " 13000 ")

    assert desktop_frontend_port() == 13000
    assert frontend_port() == 13000


@pytest.mark.parametrize("value", ["", "  ", "not-a-port", "0", "65536", "-1", "3000.5"])
def test_a_malformed_or_out_of_range_port_is_not_a_port(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, value)

    assert desktop_frontend_port() is None
    assert frontend_port() is None


@pytest.mark.parametrize("value", ["1", "65535"])
def test_the_ends_of_the_port_range_are_ports(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, value)

    assert desktop_frontend_port() == int(value)


def test_the_launcher_reports_the_port_it_bound() -> None:
    register_frontend_launcher(_Launcher(port=3001))

    assert frontend_port() == 3001
    assert desktop_frontend_port() is None


def test_the_launcher_wins_over_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, "13000")
    register_frontend_launcher(_Launcher(port=3001))

    assert frontend_port() == 3001


def test_a_restart_that_moves_the_port_is_followed() -> None:
    launcher = _Launcher(port=3001)
    register_frontend_launcher(launcher)

    launcher.port = 3002

    assert frontend_port() == 3002
