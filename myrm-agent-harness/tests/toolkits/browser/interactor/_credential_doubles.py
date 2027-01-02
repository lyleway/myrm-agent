"""Builders shared by the credential fill tests: a field as the page reports it, its element handle, and a vault."""

from __future__ import annotations

from unittest.mock import AsyncMock

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import CredentialVault
from myrm_agent_harness.toolkits.browser.session.credential_target import FieldAttributes

PAGE_ORIGIN = "https://page.example"
VAULT_GETTER = "myrm_agent_harness.core.security.credential_vault.get_global_credential_vault"
PASSWORD_FIELD: FieldAttributes = {
    "tag": "input",
    "type": "password",
    "autocomplete": "",
    "name": "",
    "id": "",
    "placeholder": "",
    "ariaLabel": "Password",
    "editable": True,
    "origin": PAGE_ORIGIN,
}
OTP_FIELD: FieldAttributes = {
    "tag": "input",
    "type": "text",
    "autocomplete": "one-time-code",
    "name": "",
    "id": "",
    "placeholder": "",
    "ariaLabel": "Code",
    "editable": True,
    "origin": PAGE_ORIGIN,
}


def field_element(field: FieldAttributes, *, outcome: str = "filled") -> AsyncMock:
    """An element handle that answers the attribute read with *field* and the origin-checked write with *outcome*."""
    element = AsyncMock()
    element.evaluate.side_effect = [field, outcome]
    return element


def field_locator(element: AsyncMock) -> AsyncMock:
    """A locator that resolves to *element*."""
    locator = AsyncMock()
    locator.element_handle.return_value = element
    return locator


def assert_every_handle_disposed(element: AsyncMock, locator: AsyncMock) -> None:
    """Every element handle taken for the interaction (the owner-frame read and the fill) is disposed once."""
    assert element.dispose.await_count == locator.element_handle.await_count


def vault_with(label: str, *, password: str | None = None, totp_seed: str | None = None) -> CredentialVault:
    """A vault holding *label*, bound to the page origin the field fixtures report."""
    vault = CredentialVault()
    vault.add_credential(
        label,
        binding=CredentialBinding.of(origin=PAGE_ORIGIN, desktop_app_id=None),
        password=password,
        totp_seed=totp_seed,
    )
    return vault
