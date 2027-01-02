"""TunnelManager against a stand-in ``cloudflared`` executable: the real subprocess, pipes and watchdog, no network.

The stand-in is a shell script put ahead of PATH. Each case scripts one thing cloudflared does on a real machine:
a slow start, a log far bigger than a pipe buffer, a failure line naming cloudflared's own API host, an exit before any
URL, a hostname whose edge connection registers late or never, and an exit while the tunnel is up.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from app.remote_access import tunnel_manager as tunnel_module
from app.remote_access.tunnel_manager import TunnelManager, TunnelState, TunnelStatus

_URL = "https://stand-in-tunnel.trycloudflare.com"
_URL_LINE = f'echo "INF |  {_URL}  |" >&2\n'
_REGISTERED_LINE = 'echo "INF Registered tunnel connection connIndex=0 location=sin01 protocol=quic" >&2\n'
_CONNECTED = _URL_LINE + _REGISTERED_LINE
# A POSIX pipe holds 64 KiB; 4000 lines of about 100 bytes is several times that.
_LOG_FLOOD = (
    "i=0\n"
    "while [ $i -lt 4000 ]; do\n"
    '  echo "INF filler line that only exists to fill the pipe buffer of the process that reads the log ......." >&2\n'
    "  i=$((i+1))\n"
    "done\n"
)
_STAY_UP = "exec sleep 30\n"
_FIRST_LAUNCH = "tunnel --url http://127.0.0.1:1"
_HTTP2_LAUNCH = f"{_FIRST_LAUNCH} --protocol http2"

InstallCloudflared = Callable[[str], None]


@pytest.fixture
def install_cloudflared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> InstallCloudflared:
    """Put a stand-in ``cloudflared`` with this shell body ahead of PATH; every launch appends its arguments to a file."""

    def install(body: str) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        script = bin_dir / "cloudflared"
        script.write_text('#!/bin/sh\necho "$*" >> "$0.launches"\n' + body, encoding="utf-8")
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    return install


def _launches(tmp_path: Path) -> list[str]:
    """The arguments of every cloudflared launch so far, one entry per launch."""
    record = tmp_path / "bin" / "cloudflared.launches"
    return record.read_text(encoding="utf-8").splitlines() if record.exists() else []


@pytest.fixture
async def manager() -> AsyncIterator[TunnelManager]:
    tunnel = TunnelManager()
    yield tunnel
    await tunnel.shutdown()


async def _until(condition: Callable[[], bool], *, seconds: float = 5.0) -> bool:
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


async def test_the_url_is_published_after_a_silent_start(install_cloudflared: InstallCloudflared, manager: TunnelManager) -> None:
    install_cloudflared('echo "INF Requesting new quick Tunnel on trycloudflare.com..." >&2\nsleep 1\n' + _CONNECTED + _STAY_UP)

    status = await manager.start(local_port=1)

    assert (status.state, status.public_url, status.error) == (TunnelState.RUNNING, _URL, "")


async def test_the_log_is_read_after_the_url_so_cloudflared_never_blocks_on_a_full_pipe(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, tmp_path: Path
) -> None:
    flooded = tmp_path / "flooded"
    install_cloudflared(_CONNECTED + _LOG_FLOOD + f'touch "{flooded}"\n' + _STAY_UP)

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.RUNNING
    assert await _until(flooded.exists), "cloudflared stalled writing its log"


async def test_an_exit_before_any_url_reports_the_last_log_line_and_is_not_retried(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, tmp_path: Path
) -> None:
    install_cloudflared('echo "ERR failed to request quick Tunnel: i/o timeout" >&2\nexit 1\n')

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.ERROR
    assert status.public_url == ""
    assert status.error == "cloudflared exited before publishing a public URL: ERR failed to request quick Tunnel: i/o timeout"
    assert _launches(tmp_path) == [_FIRST_LAUNCH]


async def test_the_api_host_in_a_failure_line_is_not_taken_for_the_tunnel(
    install_cloudflared: InstallCloudflared, manager: TunnelManager
) -> None:
    failure = 'ERR failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel": context deadline exceeded'
    install_cloudflared(f"echo '{failure}' >&2\nexit 1\n")

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.ERROR
    assert status.public_url == ""
    assert status.error == f"cloudflared exited before publishing a public URL: {failure}"


async def test_no_url_within_the_deadline_stops_the_process(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The deadline must outlast the fake process's first log line under load: a 0.5 s deadline raced the log reader,
    # and a line read after the timeout is missing from the error message.
    monkeypatch.setattr(tunnel_module, "_START_TIMEOUT_SECONDS", 5.0)
    install_cloudflared('echo "INF Requesting new quick Tunnel on trycloudflare.com..." >&2\n' + _STAY_UP)

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.ERROR
    assert status.error == "Timed out waiting for cloudflared public URL: INF Requesting new quick Tunnel on trycloudflare.com..."
    assert manager._process is None


async def test_a_hostname_is_not_running_until_its_edge_connection_registers(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, tmp_path: Path
) -> None:
    registered = tmp_path / "registered"
    install_cloudflared(_URL_LINE + f'while [ ! -e "{registered}" ]; do sleep 0.05; done\n' + _REGISTERED_LINE + _STAY_UP)

    starting = asyncio.create_task(manager.start(local_port=1))
    assert await _until(lambda: any(_URL in line for line in manager._log_tail)), "the hostname was never printed"

    assert not starting.done()
    assert manager.status() == TunnelStatus(TunnelState.STARTING)

    registered.touch()
    status = await starting
    assert (status.state, status.public_url, status.error) == (TunnelState.RUNNING, _URL, "")


async def test_a_hostname_that_never_registers_is_retried_over_http2(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(tunnel_module, "_REGISTER_TIMEOUT_SECONDS", 0.5)
    install_cloudflared(f'case "$*" in\n  *"--protocol http2"*) {_CONNECTED} ;;\n  *) {_URL_LINE} ;;\nesac\n' + _STAY_UP)

    status = await manager.start(local_port=1)

    assert (status.state, status.public_url, status.error) == (TunnelState.RUNNING, _URL, "")
    assert _launches(tmp_path) == [_FIRST_LAUNCH, _HTTP2_LAUNCH]


async def test_a_hostname_that_never_registers_over_http2_either_is_an_error(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(tunnel_module, "_REGISTER_TIMEOUT_SECONDS", 0.3)
    install_cloudflared(_URL_LINE + _STAY_UP)

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.ERROR
    assert status.public_url == ""
    assert status.error == "cloudflared published a public URL but its edge connection never registered: INF |  " + _URL + "  |"
    assert manager._process is None
    assert _launches(tmp_path) == [_FIRST_LAUNCH, _HTTP2_LAUNCH]


async def test_a_cancelled_start_leaves_no_cloudflared_behind(
    install_cloudflared: InstallCloudflared, manager: TunnelManager
) -> None:
    install_cloudflared(_URL_LINE + _STAY_UP)
    starting = asyncio.create_task(manager.start(local_port=1))
    assert await _until(lambda: manager._process is not None and bool(manager._log_tail)), "cloudflared never started"
    process = manager._process
    assert process is not None

    starting.cancel()
    await asyncio.gather(starting, return_exceptions=True)

    assert process.returncode is not None
    assert manager._process is None
    assert manager.status() == TunnelStatus(TunnelState.STOPPED)


async def test_stop_ends_the_process_and_clears_the_tunnel(
    install_cloudflared: InstallCloudflared, manager: TunnelManager
) -> None:
    install_cloudflared(_CONNECTED + _STAY_UP)
    await manager.start(local_port=1)
    process = manager._process
    assert process is not None

    status = await manager.stop()

    assert (status.state, status.public_url) == (TunnelState.STOPPED, "")
    assert process.returncode is not None
    assert manager._log_task is None


async def test_an_exit_while_running_is_reported_with_the_last_log_line(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tunnel_module, "_WATCHDOG_INTERVAL_SECONDS", 0.05)
    install_cloudflared(_CONNECTED + 'sleep 0.3\necho "ERR connection to the edge lost" >&2\nexit 3\n')
    await manager.start(local_port=1)

    assert await _until(lambda: manager.status().state == TunnelState.ERROR)

    status = manager.status()
    assert status.public_url == ""
    assert status.error == "cloudflared exited with code 3: ERR connection to the edge lost"
