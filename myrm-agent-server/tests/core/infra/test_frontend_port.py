"""The browser-reachable frontend port is the one this process serves or the WebUI process registered.

The desktop WebView port is a loopback origin for CORS only; LAN/tunnel/relay clients reach the Python server port where
the packaged sidecar serves the SPA. A process that serves no SPA says so instead of guessing 3000.
"""

from __future__ import annotations

import pytest

from app.core.infra import frontend_port as frontend_port_module
from app.core.infra.frontend_port import (
    DESKTOP_FRONTEND_PORT_ENV,
    desktop_frontend_port,
    frontend_port,
    register_frontend_port,
)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DESKTOP_FRONTEND_PORT_ENV, raising=False)
    monkeypatch.delenv("MYRM_FRONTEND_DIST_DIR", raising=False)
    monkeypatch.setattr(frontend_port_module, "_registered_port", None)


def test_a_process_nobody_told_does_not_know() -> None:
    assert frontend_port() is None


def test_the_desktop_shell_webview_port_is_loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, " 13000 ")

    assert desktop_frontend_port() == 13000
    assert frontend_port() is None


@pytest.mark.parametrize("value", ["", "  ", "not-a-port", "0", "65536", "-1", "3000.5"])
def test_a_malformed_or_out_of_range_port_is_not_a_port(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, value)

    assert desktop_frontend_port() is None
    assert frontend_port() is None


@pytest.mark.parametrize("value", ["1", "65535"])
def test_the_ends_of_the_port_range_are_ports(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, value)

    assert desktop_frontend_port() == int(value)


def test_the_webui_process_reports_the_port_it_binds() -> None:
    register_frontend_port(3001)

    assert frontend_port() == 3001
    assert desktop_frontend_port() is None


def test_the_registered_port_wins_over_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, "13000")
    register_frontend_port(3001)

    assert frontend_port() == 3001


def test_a_packaged_python_server_exposes_its_own_listen_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DESKTOP_FRONTEND_PORT_ENV, "13000")
    monkeypatch.setenv("MYRM_FRONTEND_DIST_DIR", "/app/frontend_dist")
    from app.server import runtime_dev_info

    monkeypatch.setattr(
        runtime_dev_info,
        "get_runtime_dev_info",
        lambda: {
            "dev_mode": "split_dev",
            "listen_port": 18080,
            "listen_host": "0.0.0.0",
            "backend_port": 18080,
            "webui_dev_port": 3000,
        },
    )

    assert frontend_port() == 18080


@pytest.mark.parametrize("value", [0, -1, 65536])
def test_an_out_of_range_registered_port_is_ignored(value: int) -> None:
    register_frontend_port(value)

    assert frontend_port() is None
