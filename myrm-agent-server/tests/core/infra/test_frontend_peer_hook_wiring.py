"""The launcher finds the checked-in frontend and starts it with the front door hook preloaded.

A stand-in ``server.js`` echoes the ``X-Forwarded-For`` its process sees; the real launcher spawns it the way it spawns
Next, so the chain the stand-in reports is the chain the backend would be handed.
"""

from __future__ import annotations

import shutil
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from app.core.infra.frontend_launcher import FrontendEnvironmentError, FrontendLauncher
from app.core.infra.frontend_launcher.common import _FRONT_DOOR_PEER_HOOK, _FRONTEND_DIR

_ECHO_SERVER = """
require('http')
  .createServer((req, res) => res.end(req.headers['x-forwarded-for'] || ''))
  .listen(Number(process.env.PORT), process.env.HOSTNAME);
"""

_LAUNCHER = "app.core.infra.frontend_launcher"


def test_the_launcher_looks_for_the_frontend_beside_the_server_directory() -> None:
    checkout = Path(__file__).resolve().parents[4]

    assert _FRONTEND_DIR == checkout / "myrm-agent-frontend"
    assert _FRONT_DOOR_PEER_HOOK.is_file()


@pytest.fixture
def frontend(tmp_path: Path) -> Iterator[FrontendLauncher]:
    (tmp_path / "server.js").write_text(_ECHO_SERVER)
    launcher = FrontendLauncher(frontend_port=38917)
    with (
        patch(f"{_LAUNCHER}.launcher._resolve_standalone_dir", return_value=tmp_path),
        patch(f"{_LAUNCHER}.checks.check_build_artifacts"),
        patch(f"{_LAUNCHER}.assets.ensure_standalone_assets"),
        patch(f"{_LAUNCHER}.assets.patch_nextjs_rewrites"),
    ):
        assert launcher.start()
        try:
            yield launcher
        finally:
            launcher.stop()


def _chain_the_frontend_sees(launcher: FrontendLauncher, sent: str | None) -> str:
    request = urllib.request.Request(launcher.url)
    if sent is not None:
        request.add_header("X-Forwarded-For", sent)
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
        body: bytes = response.read()
    return body.decode()


@pytest.mark.skipif(shutil.which("node") is None, reason="the frontend runs on node")
@pytest.mark.parametrize(
    ("sent", "seen"),
    [
        pytest.param(None, "127.0.0.1", id="nothing-sent-the-peer-alone"),
        pytest.param("203.0.113.7", "203.0.113.7, 127.0.0.1", id="visitor-value-kept-peer-appended"),
        pytest.param("127.0.0.1", "127.0.0.1, 127.0.0.1", id="forged-loopback-is-not-replaced"),
    ],
)
def test_the_frontend_started_by_the_launcher_states_its_tcp_peer(
    frontend: FrontendLauncher, sent: str | None, seen: str
) -> None:
    assert _chain_the_frontend_sees(frontend, sent) == seen


def test_a_missing_hook_stops_the_frontend_from_starting(tmp_path: Path) -> None:
    with (
        patch(f"{_LAUNCHER}.checks._FRONT_DOOR_PEER_HOOK", tmp_path / "front-door-peer-hook.cjs"),
        patch(f"{_LAUNCHER}.checks.check_build_artifacts"),
        patch("subprocess.Popen") as popen,
        pytest.raises(FrontendEnvironmentError, match="front door hook"),
    ):
        FrontendLauncher().start()

    popen.assert_not_called()
