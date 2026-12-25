"""The one exit through which WebUI credentials are revoked: which classes each operation revokes, in which order, what is recorded."""

from __future__ import annotations

import asyncio
import importlib
import time
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from starlette.requests import Request

from app.core.security.auth.connection_registry import ConnectionRegistry, CredentialClass, TrackedConnection
from app.remote_access.pairing import MOBILE_HUB_LIST_PURPOSE, create_pairing_token, parse_pairing_token
from app.services.webui.admin_store import WebuiAdminRecord, load_admin, save_admin
from app.services.webui.auth_service import AdminPasswordLockedError, WebuiAuthService
from app.services.webui.passwords import hash_password, verify_password
from app.services.webui.protection_store import is_password_protection_enabled, set_password_protection_enabled
from app.services.webui.session import create_session_value, parse_session_value

# The module ``WebuiAuthService`` runs from. ``from app.services.webui import auth_service`` would read the package attribute,
# which a dotted ``--cov=app.pkg.module`` source can leave pointing at a copy that coverage dropped from ``sys.modules``;
# patching that copy would leave the service on its own, unpatched globals.
auth_module = importlib.import_module("app.services.webui.auth_service")

pytestmark = pytest.mark.usefixtures("tokens")

PASSWORD = "Str0ng!Pass"
NEW_PASSWORD = "NewStr0ng!Pass"
CLIENT = "10.0.0.1"


def _request() -> Request:
    return cast(Request, SimpleNamespace(client=SimpleNamespace(host=CLIENT)))


def _configure_admin() -> None:
    save_admin("admin", hash_password(PASSWORD))


def _names(classes: Iterable[CredentialClass]) -> str:
    return ",".join(sorted(credential_class.value for credential_class in classes))


class _Exit:
    """Stands in for every collaborator of the exit and records the order in which they are called, state writes included."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.events: list[str] = []

        def recording_save_admin(username: str, password_hash: str) -> WebuiAdminRecord:
            self.events.append("save_admin")
            return save_admin(username, password_hash)

        def recording_set_protection(enabled: bool) -> None:
            self.events.append(f"protection:{'on' if enabled else 'off'}")
            set_password_protection_enabled(enabled)

        monkeypatch.setattr(auth_module, "save_admin", recording_save_admin)
        monkeypatch.setattr(auth_module, "set_password_protection_enabled", recording_set_protection)
        monkeypatch.setattr(auth_module, "rotate_session_signing_key", lambda: self.events.append("rotate:session"))
        monkeypatch.setattr(auth_module, "rotate_pairing_key", lambda: self.events.append("rotate:pair"))
        monkeypatch.setattr(auth_module, "connection_registry", self)
        monkeypatch.setattr(auth_module, "report_revocation", self._report)

    async def revoke(self, classes: Iterable[CredentialClass]) -> int:
        self.events.append(f"revoke:{_names(classes)}")
        return 7

    def _report(self, reason: str, *, client: str, classes: Iterable[CredentialClass], closed: int) -> None:
        self.events.append(f"audit:{reason}:{client}:{_names(classes)}:{closed}")


@pytest.fixture(autouse=True)
def _no_audit_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.middleware.auth_audit.AUDIT_LOG_FILE", tmp_path / "logs" / "auth_audit.jsonl")


@pytest.fixture
def exit_calls(monkeypatch: pytest.MonkeyPatch) -> _Exit:
    return _Exit(monkeypatch)


async def test_changing_the_password_stores_it_then_rotates_both_keys_then_closes_browser_and_pair_connections_then_audits(
    exit_calls: _Exit,
) -> None:
    _configure_admin()

    username = await WebuiAuthService().change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)

    assert username == "admin"
    assert exit_calls.events == [
        "save_admin",
        "rotate:session",
        "rotate:pair",
        "revoke:browser,pair",
        f"audit:change_password:{CLIENT}:browser,pair:7",
    ]
    admin = load_admin()
    assert admin is not None
    assert verify_password(NEW_PASSWORD, admin.password_hash)


async def test_turning_protection_on_stores_it_then_revokes_all_three_classes_in_the_same_order(exit_calls: _Exit) -> None:
    await WebuiAuthService().update_protection_enabled(_request(), enabled=True)

    assert exit_calls.events == [
        "protection:on",
        "rotate:session",
        "rotate:pair",
        "revoke:browser,open_network,pair",
        f"audit:protection_enabled:{CLIENT}:browser,open_network,pair:7",
    ]
    assert is_password_protection_enabled()


@pytest.mark.parametrize(
    ("classes", "rotations"),
    [
        ({CredentialClass.BROWSER}, ["rotate:session"]),
        ({CredentialClass.PAIR}, ["rotate:pair"]),
        ({CredentialClass.OPEN_NETWORK}, []),
    ],
    ids=["browser", "pair", "open-network"],
)
async def test_a_key_is_rotated_exactly_when_its_class_is_revoked(
    exit_calls: _Exit, classes: set[CredentialClass], rotations: list[str]
) -> None:
    await WebuiAuthService()._revoke_credentials(_request(), frozenset(classes), "change_password")  # noqa: SLF001

    assert exit_calls.events == [*rotations, f"revoke:{_names(classes)}", f"audit:change_password:{CLIENT}:{_names(classes)}:7"]


async def test_turning_protection_off_revokes_nothing(exit_calls: _Exit) -> None:
    set_password_protection_enabled(True)

    await WebuiAuthService().update_protection_enabled(_request(), enabled=False)

    assert exit_calls.events == ["protection:off"]
    assert not is_password_protection_enabled()


async def test_disabling_protection_with_the_password_revokes_nothing(exit_calls: _Exit) -> None:
    _configure_admin()
    set_password_protection_enabled(True)

    WebuiAuthService().disable_password_protection(_request(), password=PASSWORD)

    assert exit_calls.events == ["protection:off"]
    assert not is_password_protection_enabled()


@pytest.mark.parametrize(
    ("current", "new", "error"),
    [("wrong", NEW_PASSWORD, "Invalid current password"), (PASSWORD, "short", "at least 8 characters")],
    ids=["wrong-current-password", "new-password-too-short"],
)
async def test_a_refused_password_change_revokes_nothing(exit_calls: _Exit, current: str, new: str, error: str) -> None:
    _configure_admin()

    with pytest.raises(ValueError, match=error):
        await WebuiAuthService().change_password(_request(), current_password=current, new_password=new)

    assert exit_calls.events == []


async def test_a_password_change_without_an_admin_revokes_nothing(exit_calls: _Exit) -> None:
    with pytest.raises(ValueError, match="not configured"):
        await WebuiAuthService().change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)

    assert exit_calls.events == []


async def test_a_locked_client_cannot_trigger_a_revocation(exit_calls: _Exit) -> None:
    _configure_admin()
    service = WebuiAuthService()
    for _ in range(5):
        with pytest.raises(ValueError, match="Invalid current password"):
            await service.change_password(_request(), current_password="wrong", new_password=NEW_PASSWORD)

    with pytest.raises(AdminPasswordLockedError):
        await service.change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)

    assert exit_calls.events == []


@pytest.mark.parametrize(
    ("operation", "revoked", "survivors"),
    [
        ("change_password", {CredentialClass.BROWSER, CredentialClass.PAIR}, {CredentialClass.OPEN_NETWORK}),
        ("protection_enabled", set(CredentialClass), set()),
    ],
)
async def test_the_registry_closes_the_connections_of_exactly_the_revoked_classes_before_the_call_returns(
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    revoked: set[CredentialClass],
    survivors: set[CredentialClass],
) -> None:
    registry = ConnectionRegistry()
    monkeypatch.setattr(auth_module, "connection_registry", registry)
    closed: set[CredentialClass] = set()
    for credential_class in CredentialClass:

        async def close(cls: CredentialClass = credential_class) -> None:
            closed.add(cls)

        registry.register(TrackedConnection(credential_class, close))
    service = WebuiAuthService()
    _configure_admin()

    if operation == "change_password":
        await service.change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)
    else:
        await service.update_protection_enabled(_request(), enabled=True)

    assert closed == revoked
    assert registry.live_count() == len(survivors)


async def test_closes_that_never_finish_hold_the_call_for_the_bound_only_and_the_old_session_is_dead_before_they_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = ConnectionRegistry()
    monkeypatch.setattr(auth_module, "connection_registry", registry)
    _configure_admin()
    cookie = create_session_value("admin")
    session_seen_by_each_close: list[str | None] = []
    peer_reads = asyncio.Event()

    async def close() -> None:
        session_seen_by_each_close.append(parse_session_value(cookie))
        await peer_reads.wait()

    for _ in range(3):
        registry.register(TrackedConnection(CredentialClass.BROWSER, close))

    started = time.monotonic()
    await WebuiAuthService().change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)
    elapsed = time.monotonic() - started

    assert session_seen_by_each_close == [None, None, None]
    assert 0.9 <= elapsed < 3.0
    assert parse_session_value(cookie) is None
    peer_reads.set()
    await asyncio.sleep(0)


async def test_changing_the_password_signs_out_browsers_and_phones_through_the_rotated_keys() -> None:
    _configure_admin()
    cookie = create_session_value("admin")
    ticket = create_pairing_token(chat_id="chat", purpose=MOBILE_HUB_LIST_PURPOSE)
    assert parse_session_value(cookie) == "admin"
    assert parse_pairing_token(ticket) is not None

    await WebuiAuthService().change_password(_request(), current_password=PASSWORD, new_password=NEW_PASSWORD)

    assert parse_session_value(cookie) is None
    assert parse_pairing_token(ticket) is None


async def test_turning_protection_on_rotates_both_keys_and_turning_it_off_rotates_neither() -> None:
    cookie = create_session_value("admin")
    ticket = create_pairing_token(chat_id="chat", purpose=MOBILE_HUB_LIST_PURPOSE)
    service = WebuiAuthService()

    await service.update_protection_enabled(_request(), enabled=False)
    assert parse_session_value(cookie) == "admin"
    assert parse_pairing_token(ticket) is not None

    await service.update_protection_enabled(_request(), enabled=True)
    assert parse_session_value(cookie) is None
    assert parse_pairing_token(ticket) is None
