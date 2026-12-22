"""TunnelManager against a stand-in ``cloudflared`` executable: the real subprocess, pipes and watchdog, no network.

The stand-in is a shell script put ahead of PATH. Each case scripts one thing cloudflared does on a real machine:
a slow start, a log far bigger than a pipe buffer, an exit before any URL, and an exit while the tunnel is up.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from app.remote_access import tunnel_manager as tunnel_module
from app.remote_access.tunnel_manager import TunnelManager, TunnelState

_URL = "https://stand-in-tunnel.trycloudflare.com"
_URL_LINE = f'echo "INF |  {_URL}  |" >&2\n'
# A POSIX pipe holds 64 KiB; 4000 lines of about 100 bytes is several times that.
_LOG_FLOOD = (
    "i=0\n"
    "while [ $i -lt 4000 ]; do\n"
    '  echo "INF filler line that only exists to fill the pipe buffer of the process that reads the log ......." >&2\n'
    "  i=$((i+1))\n"
    "done\n"
)
_STAY_UP = "exec sleep 30\n"

InstallCloudflared = Callable[[str], None]


@pytest.fixture
def install_cloudflared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> InstallCloudflared:
    """Put a stand-in ``cloudflared`` with this shell body ahead of PATH."""

    def install(body: str) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        script = bin_dir / "cloudflared"
        script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    return install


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
    install_cloudflared('echo "INF Requesting new quick Tunnel on trycloudflare.com..." >&2\nsleep 1\n' + _URL_LINE + _STAY_UP)

    status = await manager.start(local_port=1)

    assert (status.state, status.public_url, status.error) == (TunnelState.RUNNING, _URL, "")


async def test_the_log_is_read_after_the_url_so_cloudflared_never_blocks_on_a_full_pipe(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, tmp_path: Path
) -> None:
    flooded = tmp_path / "flooded"
    install_cloudflared(_URL_LINE + _LOG_FLOOD + f'touch "{flooded}"\n' + _STAY_UP)

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.RUNNING
    assert await _until(flooded.exists), "cloudflared stalled writing its log"


async def test_an_exit_before_any_url_reports_the_last_log_line(
    install_cloudflared: InstallCloudflared, manager: TunnelManager
) -> None:
    install_cloudflared('echo "ERR failed to request quick Tunnel: i/o timeout" >&2\nexit 1\n')

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.ERROR
    assert status.public_url == ""
    assert status.error == "cloudflared exited before publishing a public URL: ERR failed to request quick Tunnel: i/o timeout"


async def test_no_url_within_the_deadline_stops_the_process(
    install_cloudflared: InstallCloudflared, manager: TunnelManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tunnel_module, "_START_TIMEOUT_SECONDS", 0.5)
    install_cloudflared('echo "INF Requesting new quick Tunnel on trycloudflare.com..." >&2\n' + _STAY_UP)

    status = await manager.start(local_port=1)

    assert status.state == TunnelState.ERROR
    assert status.error == "Timed out waiting for cloudflared public URL: INF Requesting new quick Tunnel on trycloudflare.com..."
    assert manager._process is None


async def test_stop_ends_the_process_and_clears_the_tunnel(
    install_cloudflared: InstallCloudflared, manager: TunnelManager
) -> None:
    install_cloudflared(_URL_LINE + _STAY_UP)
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
    install_cloudflared(_URL_LINE + 'sleep 0.3\necho "ERR connection to the edge lost" >&2\nexit 3\n')
    await manager.start(local_port=1)

    assert await _until(lambda: manager.status().state == TunnelState.ERROR)

    status = manager.status()
    assert status.public_url == ""
    assert status.error == "cloudflared exited with code 3: ERR connection to the edge lost"
