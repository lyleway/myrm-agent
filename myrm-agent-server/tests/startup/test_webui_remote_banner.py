"""The WebUI startup banner tells a remote operator what a reverse proxy in front of the server must pass on, and hands a
phone a link that opens.

A proxy on the same machine that forwards neither the public Host header nor the client address is
indistinguishable from a local client, so the banner has to name that requirement where it recommends a proxy.
The setup and login pages belong to the frontend, so the link and the QR code point at the frontend's port, not the
backend's, and never at an address that does not exist. The link lands on the page that can take its token: the setup page
while no admin exists, the login page once one does (the setup page only refuses on an instance that has an admin).
"""

from __future__ import annotations

import webbrowser
from dataclasses import dataclass

import pytest

from app.core.infra import frontend_launcher
from app.core.infra import frontend_port as frontend_port_module
from app.core.infra.frontend_port import frontend_port
from app.services.webui import entry_link
from app.services.webui.temp_token import temp_token_service
from app.startup import uvicorn_runner
from app.startup.uvicorn_runner import _setup_webui_mode

_BACKEND_PORT = 8080
_FRONTEND_PORT = 3001
_LAN_IP = "10.1.2.3"


@dataclass
class _Frontend:
    """What the banner reads from a started frontend."""

    port: int = _FRONTEND_PORT

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@pytest.fixture(autouse=True)
def _offline_banner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the printed text is under test: no frontend process, no real setup token, no admin on disk."""
    monkeypatch.setattr(frontend_launcher, "launch_frontend", lambda **_: None)
    monkeypatch.setattr(temp_token_service, "generate_token", lambda: "setup-token")
    monkeypatch.setattr(frontend_port_module, "_launcher", None)
    _admin_exists(monkeypatch, False)


@pytest.fixture
def qr_targets(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The addresses the banner turned into QR codes."""
    targets: list[str] = []
    monkeypatch.setattr(uvicorn_runner, "_display_qrcode_terminal", targets.append)
    return targets


def _boot(monkeypatch: pytest.MonkeyPatch, *, lan_ip: str, frontend: _Frontend | None) -> None:
    monkeypatch.setattr(frontend_launcher, "launch_frontend", lambda **_: frontend)
    monkeypatch.setattr("myrm_agent_harness.utils.get_local_ip", lambda: lan_ip)


def _admin_exists(monkeypatch: pytest.MonkeyPatch, exists: bool) -> None:
    monkeypatch.setattr(entry_link, "admin_is_configured", lambda: exists)


# The page a one-time link lands on, by whether the instance already has an admin.
_LANDING = [pytest.param(False, "setup", id="no-admin"), pytest.param(True, "login", id="admin-exists")]


def test_remote_banner_names_what_the_proxy_must_pass_on(capsys: pytest.CaptureFixture[str]) -> None:
    _setup_webui_mode("0.0.0.0", 8080, remote_mode=True, no_qrcode=True, no_browser=True)

    banner = capsys.readouterr().out
    assert "Remote Mode - Authentication Required" in banner
    assert "reverse proxy (nginx/Caddy)" in banner
    assert "public Host header" in banner
    assert "X-Forwarded-For" in banner
    assert "skip login" in banner


def test_local_banner_carries_no_proxy_advice(capsys: pytest.CaptureFixture[str]) -> None:
    _setup_webui_mode("127.0.0.1", 8080, remote_mode=False, no_qrcode=True, no_browser=True)

    banner = capsys.readouterr().out
    assert "Local Mode - No authentication required" in banner
    assert "X-Forwarded-For" not in banner


@pytest.mark.parametrize(("admin_exists", "page"), _LANDING)
def test_entry_link_and_qr_point_at_the_frontend_page_that_takes_the_token_on_the_lan(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    qr_targets: list[str],
    admin_exists: bool,
    page: str,
) -> None:
    _admin_exists(monkeypatch, admin_exists)
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=_Frontend())

    _setup_webui_mode("0.0.0.0", _BACKEND_PORT, remote_mode=True, no_qrcode=False, no_browser=True)

    banner = capsys.readouterr().out
    entry_url = f"http://{_LAN_IP}:{_FRONTEND_PORT}/auth/{page}?token=setup-token"
    assert f"Network: http://{_LAN_IP}:{_FRONTEND_PORT}" in banner
    assert f"Entry URL (valid for 15 minutes): {entry_url}" in banner
    assert f":{_BACKEND_PORT}/auth" not in banner
    assert qr_targets == [entry_url]


@pytest.mark.parametrize(("admin_exists", "page"), _LANDING)
def test_the_browser_opened_on_this_machine_gets_the_same_page(
    monkeypatch: pytest.MonkeyPatch, admin_exists: bool, page: str
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    _admin_exists(monkeypatch, admin_exists)
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=_Frontend())

    _setup_webui_mode("0.0.0.0", _BACKEND_PORT, remote_mode=True, no_qrcode=True, no_browser=False)

    assert opened == [f"http://127.0.0.1:{_FRONTEND_PORT}/auth/{page}?token=setup-token"]


def test_the_bare_address_is_offered_when_no_setup_token_could_be_made(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], qr_targets: list[str]
) -> None:
    def _fail() -> str:
        raise RuntimeError("no token")

    monkeypatch.setattr(temp_token_service, "generate_token", _fail)
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=_Frontend())

    _setup_webui_mode("0.0.0.0", _BACKEND_PORT, remote_mode=True, no_qrcode=False, no_browser=True)

    bare = f"http://{_LAN_IP}:{_FRONTEND_PORT}"
    assert f"Access: {bare}" in capsys.readouterr().out
    assert qr_targets == [bare]


@pytest.mark.parametrize(("admin_exists", "page"), _LANDING)
def test_the_entry_path_is_handed_over_without_a_link_when_the_machine_has_no_lan_address(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    qr_targets: list[str],
    admin_exists: bool,
    page: str,
) -> None:
    """A host with a public address on its network card, a container or an offline machine has no address to build a
    link on, but the one-time token is still the only way into the first setup and what lets another device in after it."""
    _admin_exists(monkeypatch, admin_exists)
    _boot(monkeypatch, lan_ip="", frontend=_Frontend())

    _setup_webui_mode("0.0.0.0", _BACKEND_PORT, remote_mode=True, no_qrcode=False, no_browser=True)

    banner = capsys.readouterr().out
    assert "No private network address found" in banner
    assert "Other devices cannot reach this server" not in banner
    assert f"Entry path (valid for 15 minutes): /auth/{page}?token=setup-token" in banner
    assert f"frontend port {_FRONTEND_PORT}" in banner
    assert "http://:" not in banner
    assert qr_targets == []


def test_nothing_is_handed_over_when_there_is_neither_an_address_nor_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], qr_targets: list[str]
) -> None:
    def _fail() -> str:
        raise RuntimeError("no token")

    monkeypatch.setattr(temp_token_service, "generate_token", _fail)
    _boot(monkeypatch, lan_ip="", frontend=_Frontend())

    _setup_webui_mode("0.0.0.0", _BACKEND_PORT, remote_mode=True, no_qrcode=False, no_browser=True)

    banner = capsys.readouterr().out
    assert "No private network address found" in banner
    assert "/auth/" not in banner
    assert qr_targets == []


def test_no_link_is_offered_when_there_is_no_frontend_to_open(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], qr_targets: list[str]
) -> None:
    """The backend serves no setup or login page, so a link to its port would only be a 404."""
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=None)

    _setup_webui_mode("0.0.0.0", _BACKEND_PORT, remote_mode=True, no_qrcode=False, no_browser=True)

    banner = capsys.readouterr().out
    assert "Other devices cannot reach this server" in banner
    assert _LAN_IP not in banner
    assert "/auth/" not in banner
    assert qr_targets == []


def test_the_started_frontend_is_registered_for_the_phone_links(monkeypatch: pytest.MonkeyPatch) -> None:
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=_Frontend(port=3007))

    _setup_webui_mode("127.0.0.1", _BACKEND_PORT, remote_mode=False, no_qrcode=True, no_browser=True)

    assert frontend_port() == 3007


def test_no_frontend_port_is_registered_when_the_frontend_did_not_start(monkeypatch: pytest.MonkeyPatch) -> None:
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=None)

    _setup_webui_mode("127.0.0.1", _BACKEND_PORT, remote_mode=False, no_qrcode=True, no_browser=True)

    assert frontend_port() is None


def test_local_mode_shows_the_local_frontend_in_the_qr(monkeypatch: pytest.MonkeyPatch, qr_targets: list[str]) -> None:
    _boot(monkeypatch, lan_ip=_LAN_IP, frontend=_Frontend())

    _setup_webui_mode("127.0.0.1", _BACKEND_PORT, remote_mode=False, no_qrcode=False, no_browser=True)

    assert qr_targets == [f"http://127.0.0.1:{_FRONTEND_PORT}"]
