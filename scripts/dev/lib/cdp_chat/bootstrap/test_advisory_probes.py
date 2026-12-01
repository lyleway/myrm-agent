"""Unit tests for the advisory probes of the bootstrap: a probe that cannot answer never fails the run."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from dev_gate.contract import SHELL_PROBE_STALL_FAIL_FAST_SEC

from cdp_chat.bootstrap.binding import _BootstrapBinding
from cdp_chat.bootstrap.clock import _shell_probe_stall_cap_sec

_SIGNOFF_BASE_CAP_SEC = max(float(SHELL_PROBE_STALL_FAIL_FAST_SEC), 180.0)


class _HangsUpMidBody(BaseHTTPRequestHandler):
    """Promises a 400-byte JSON body, sends a few bytes and closes the connection."""

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "400")
        self.end_headers()
        self.wfile.write(b'{"provider": {"is_')

    def log_message(self, format: str, *args: object) -> None:
        """Keep the access line of every request out of the test output."""


@pytest.fixture
def half_reply_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    server = HTTPServer(("127.0.0.1", 0), _HangsUpMidBody)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    monkeypatch.setenv("E2E_API_BASE", f"http://127.0.0.1:{server.server_port}")
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _signoff_cap(
    monkeypatch: pytest.MonkeyPatch, peer_count: Callable[[], int]
) -> float:
    monkeypatch.setenv("E2E_SIGNOFF", "1")
    monkeypatch.setattr("chrome_mcp.client._parallel_mux_peer_count", peer_count)
    return _shell_probe_stall_cap_sec()


def _no_home_directory() -> int:
    # The mux-state lookup behind the peer count falls back to Path.home(), which raises
    # RuntimeError when no home directory can be determined.
    raise RuntimeError("Could not determine home directory.")


def test_a_provider_reply_cut_off_mid_body_reads_as_not_ready(
    half_reply_api: None,
) -> None:
    # The probe uses no transport state, so the binding needs no socket.
    binding = object.__new__(_BootstrapBinding)

    ready = asyncio.run(binding._api_provider_ready_non_blocking(timeout_sec=5.0))

    assert ready is False


def test_an_unreadable_mux_load_keeps_the_base_cap_under_signoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _signoff_cap(monkeypatch, _no_home_directory) == _SIGNOFF_BASE_CAP_SEC


def test_each_mux_peer_raises_the_cap_under_signoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _signoff_cap(monkeypatch, lambda: 2) == min(
        _SIGNOFF_BASE_CAP_SEC + 2 * 12.0, 240.0
    )
