"""A desktop fill_credential reaches a secret only in the application the credential is bound to.

The application in front of the snapshot is compared with the binding before the vault is read. A credential bound to
another application, bound only to a website, unbound, or absent from the vault never leaves the vault. The comparison
ignores case, as the desktop's app ids do.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession
from myrm_agent_harness.toolkits.computer_use.dref.types import BBox, ElementRef, SnapshotMeta

_INVOKE = "myrm_agent_harness.toolkits.computer_use.desktop_session.interact.invoke_element"
_VAULT = "myrm_agent_harness.core.security.credential_vault.get_global_credential_vault"
_LOGIN_APP = "com.example.login"


def _session_showing(app_id: str) -> tuple[DesktopSession, str]:
    """A session whose fresh snapshot shows one password field in the application *app_id*; returns it with the field's @dref."""
    config = MagicMock()
    config.screenshot_delay = 0.0
    session = DesktopSession(backend=MagicMock(), config=config)
    session._last_snapshot_time = time.time()
    meta = SnapshotMeta(ref_count=1, app_name="Login", window_title="Sign in", scope="foreground", app_id=app_id)
    field = ElementRef(ref_id="c0", role="PasswordBox", name="Password", bbox=BBox(0, 0, 100, 30), backend_key="key0")
    (ref_id,) = session._refs.adopt({"c0": field}, meta)
    session.desktop_snapshot = AsyncMock(return_value="Updated tree")
    return session, ref_id


def _vault(binding: CredentialBinding | None) -> MagicMock:
    vault = MagicMock()
    vault.binding_of.return_value = binding
    vault.get_password.return_value = "s3cret"
    return vault


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bound_app", "app_in_front"),
    [(_LOGIN_APP, _LOGIN_APP), (_LOGIN_APP, "COM.Example.Login")],
)
async def test_the_secret_is_typed_into_the_application_it_is_bound_to(bound_app: str, app_in_front: str) -> None:
    session, ref_id = _session_showing(app_in_front)
    vault = _vault(CredentialBinding.of(origin=None, desktop_app_id=bound_app))

    with patch(_INVOKE) as invoke, patch(_VAULT, return_value=vault):
        invoke.return_value.success = True
        result = await session.desktop_interact(ref=ref_id, action="fill_credential", text="my-login")

    vault.get_password.assert_called_once_with("my-login")
    invoke.assert_called_once()
    assert "[CREDENTIAL_FILLED]" in result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "binding",
    [
        CredentialBinding.of(origin=None, desktop_app_id="com.example.other"),
        CredentialBinding.of(origin="https://login.example.com", desktop_app_id=None),
        CredentialBinding(),
    ],
    ids=["bound to another application", "bound only to a website", "unbound"],
)
async def test_the_secret_stays_in_the_vault_outside_the_bound_application(binding: CredentialBinding) -> None:
    session, ref_id = _session_showing(_LOGIN_APP)
    vault = _vault(binding)

    with patch(_INVOKE) as invoke, patch(_VAULT, return_value=vault):
        result = await session.desktop_interact(ref=ref_id, action="fill_credential", text="my-login")

    assert result == "Refused to fill credential 'my-login': it is not bound to the application in front"
    vault.get_password.assert_not_called()
    invoke.assert_not_called()


@pytest.mark.asyncio
async def test_a_label_the_vault_does_not_hold_fails_before_any_secret_is_read() -> None:
    session, ref_id = _session_showing(_LOGIN_APP)
    vault = _vault(None)

    with patch(_INVOKE) as invoke, patch(_VAULT, return_value=vault):
        result = await session.desktop_interact(ref=ref_id, action="fill_credential", text="missing-login")

    assert result == "Failed to retrieve credential for label 'missing-login'"
    vault.get_password.assert_not_called()
    invoke.assert_not_called()
