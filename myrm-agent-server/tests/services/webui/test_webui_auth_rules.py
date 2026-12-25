"""Access rules and input validation of the WebUI auth service: setup-token issuance, admin creation, credential changes."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi import Response
from starlette.requests import Request

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.services.webui.admin_store import admin_is_configured, load_admin, save_admin
from app.services.webui.auth_service import WebuiAuthService
from app.services.webui.passwords import hash_password, verify_password
from app.services.webui.protection_store import is_password_protection_enabled, set_password_protection_enabled
from app.services.webui.session import SESSION_COOKIE_NAME, create_session_value
from app.services.webui.temp_token import TempTokenService

pytestmark = pytest.mark.usefixtures("tokens")

PASSWORD = "Str0ng!Pass"
NEW_PASSWORD = "NewStr0ng!Pass"
LOOPBACK = "127.0.0.1"
LAN_HOST = "203.0.113.9"  # documentation range, never loopback
HOUR = 3600


def _request(host: str = LOOPBACK, *, session_for: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if session_for is not None:
        cookie = f"{SESSION_COOKIE_NAME}={create_session_value(session_for)}"
        headers.append((b"cookie", cookie.encode("ascii")))
    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers, "client": (host, 50000)})


def _configure_admin() -> None:
    save_admin("admin", hash_password(PASSWORD))


def _remote_webui(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")


def test_setup_token_before_admin_is_issued_to_loopback_only() -> None:
    service = WebuiAuthService()

    assert service.generate_setup_token(_request(LOOPBACK))
    with pytest.raises(PermissionError, match="loopback"):
        service.generate_setup_token(_request(LAN_HOST))


def test_setup_token_after_admin_requires_a_session(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_admin()
    _remote_webui(monkeypatch)
    service = WebuiAuthService()

    with pytest.raises(PermissionError, match="Authentication required"):
        service.generate_setup_token(_request(LAN_HOST))
    assert service.generate_setup_token(_request(LAN_HOST, session_for="admin"))


def test_setup_token_issuance_is_capped_per_hour(tokens: TempTokenService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.webui, "token_max_per_hour", 2)
    tokens.generate_token()
    tokens.generate_token()
    with pytest.raises(RuntimeError, match="hourly limit"):
        tokens.generate_token()

    issued_at = time.time()

    def advance_to(seconds_after_first_issue: float) -> None:
        clock = SimpleNamespace(time=lambda: issued_at + seconds_after_first_issue)
        monkeypatch.setattr("app.services.webui.temp_token.time", clock)

    advance_to(HOUR - 60)
    with pytest.raises(RuntimeError, match="hourly limit"):
        tokens.generate_token()
    advance_to(HOUR + 60)
    assert tokens.generate_token()


def test_setup_admin_rejects_an_unknown_token() -> None:
    with pytest.raises(ValueError, match="Invalid or expired setup token"):
        WebuiAuthService().setup_admin(_request(), temp_token="unknown", username="admin", password=PASSWORD)
    assert not admin_is_configured()


@pytest.mark.parametrize(
    ("username", "password", "message"),
    [("   ", PASSWORD, "Username is required"), ("admin", "short", "at least 8 characters")],
    ids=["blank-username", "short-password"],
)
def test_setup_admin_rejects_invalid_credentials(tokens: TempTokenService, username: str, password: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        WebuiAuthService().setup_admin(_request(), temp_token=tokens.generate_token(), username=username, password=password)
    assert not admin_is_configured()


def test_setup_admin_refuses_a_second_admin(tokens: TempTokenService) -> None:
    _configure_admin()
    token = tokens.generate_token()

    with pytest.raises(ValueError, match="already configured"):
        WebuiAuthService().setup_admin(_request(), temp_token=token, username="other", password=PASSWORD)
    admin = load_admin()
    assert admin is not None
    assert admin.username == "admin"


def test_login_without_admin_is_open_when_no_password_is_required() -> None:
    assert WebuiAuthService().login(_request(), username="x", password="y") == "Local User"


def test_login_without_admin_fails_when_a_password_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    _remote_webui(monkeypatch)

    with pytest.raises(ValueError, match="not configured"):
        WebuiAuthService().login(_request(), username="x", password="y")


def test_token_exchange_fails_when_the_admin_record_vanishes_after_the_token_check(
    tokens: TempTokenService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_admin()
    token = tokens.generate_token()
    monkeypatch.setattr("app.services.webui.auth_service.load_admin", lambda: None)

    with pytest.raises(ValueError, match="not configured"):
        WebuiAuthService().exchange_temp_token(_request(), temp_token=token)


async def test_change_password_without_admin_fails() -> None:
    with pytest.raises(ValueError, match="not configured"):
        await WebuiAuthService().change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)


@pytest.mark.parametrize(
    ("current", "new", "message"),
    [("wrong", NEW_PASSWORD, "Invalid current password"), (PASSWORD, "short", "at least 8 characters")],
    ids=["wrong-current", "short-new"],
)
async def test_change_password_validates_both_passwords(current: str, new: str, message: str) -> None:
    _configure_admin()

    with pytest.raises(ValueError, match=message):
        await WebuiAuthService().change_password(_request(), current_password=current, new_password=new)
    admin = load_admin()
    assert admin is not None
    assert verify_password(PASSWORD, admin.password_hash)


def test_disable_protection_without_admin_turns_it_off() -> None:
    set_password_protection_enabled(True)

    WebuiAuthService().disable_password_protection(_request(), password="anything")

    assert not is_password_protection_enabled()


def test_disable_protection_needs_the_admin_password() -> None:
    _configure_admin()
    set_password_protection_enabled(True)
    service = WebuiAuthService()

    with pytest.raises(ValueError, match="Invalid password"):
        service.disable_password_protection(_request(), password="wrong")
    assert is_password_protection_enabled()

    service.disable_password_protection(_request(), password=PASSWORD)
    assert not is_password_protection_enabled()


def test_sandbox_instances_report_an_authenticated_local_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "sandbox")
    get_deploy_mode.cache_clear()

    status = WebuiAuthService().resolve_status(_request(LAN_HOST))

    assert (status.is_setup_done, status.is_authenticated, status.username) == (True, True, "Local User")


def test_clearing_the_session_cookie_expires_it() -> None:
    response = Response()

    WebuiAuthService().clear_session_cookie(response)

    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f'{SESSION_COOKIE_NAME}=""')
    assert "Max-Age=0" in cookie
