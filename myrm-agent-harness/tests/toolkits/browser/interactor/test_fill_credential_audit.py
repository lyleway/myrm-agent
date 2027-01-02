"""Every saved-login fill is audited by label: a write and each refusal are recorded, and no record holds the secret."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from patchright.async_api import Page

from myrm_agent_harness.core.security.audit import get_audit_entries, reset_audit_log
from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import CredentialVault
from myrm_agent_harness.toolkits.browser.session.credential_target import (
    FieldAttributes,
    not_editable_refusal,
    unbound_refusal,
    wrong_site_refusal,
)
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from tests.toolkits.browser._interactor_factory import make_interactor
from tests.toolkits.browser.interactor._credential_doubles import (
    PASSWORD_FIELD,
    VAULT_GETTER,
    field_element,
    field_locator,
    vault_with,
)

_LABEL = "github-personal"
_SECRET = "secret123"


async def _fill_password_field(field: FieldAttributes, vault: CredentialVault, outcome: str = "filled") -> None:
    """Fill the password field of a fake page with the saved login; a refusal propagates to the caller."""
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})
    with patch.object(page, "locator") as mock_resolve:
        mock_resolve.return_value = field_locator(field_element(field, outcome=outcome))
        with patch(VAULT_GETTER, return_value=vault):
            await interactor.interact("fill_credential", "e0", _LABEL)


@pytest.mark.asyncio
async def test_a_write_is_audited_as_filled_by_label_and_the_secret_appears_in_no_record() -> None:
    reset_audit_log()

    await _fill_password_field(PASSWORD_FIELD, vault_with(_LABEL, password=_SECRET))

    [entry] = get_audit_entries()
    assert (entry.tool_name, entry.decision) == ("browser_interact_tool", "CREDENTIAL_FILLED")
    assert entry.reason == f"Filled credential '{_LABEL}' into e0 of https://page.example"
    assert _SECRET not in entry.reason


@pytest.mark.asyncio
async def test_a_field_of_another_site_is_audited_as_a_denied_fill_with_the_refusal_text() -> None:
    reset_audit_log()

    with pytest.raises(ValueError):
        await _fill_password_field(
            {**PASSWORD_FIELD, "origin": "https://other.example"}, vault_with(_LABEL, password=_SECRET)
        )

    [entry] = get_audit_entries()
    assert (entry.tool_name, entry.decision) == ("browser_interact_tool", "CREDENTIAL_FILL_DENY")
    assert entry.reason == wrong_site_refusal(_LABEL)


@pytest.mark.asyncio
async def test_a_credential_with_no_bound_site_is_audited_as_a_denied_fill() -> None:
    reset_audit_log()
    vault = CredentialVault()
    vault.add_credential(_LABEL, binding=CredentialBinding(), password=_SECRET)

    with pytest.raises(ValueError):
        await _fill_password_field(PASSWORD_FIELD, vault)

    [entry] = get_audit_entries()
    assert (entry.decision, entry.reason) == ("CREDENTIAL_FILL_DENY", unbound_refusal(_LABEL))


@pytest.mark.asyncio
async def test_a_page_that_moves_before_the_write_is_audited_as_a_denied_fill() -> None:
    reset_audit_log()

    with pytest.raises(ValueError):
        await _fill_password_field(PASSWORD_FIELD, vault_with(_LABEL, password=_SECRET), outcome="wrong_origin")

    [entry] = get_audit_entries()
    assert (entry.decision, entry.reason) == ("CREDENTIAL_FILL_DENY", wrong_site_refusal(_LABEL))


@pytest.mark.asyncio
async def test_a_read_only_field_is_audited_as_a_denied_fill() -> None:
    reset_audit_log()

    with pytest.raises(ValueError):
        await _fill_password_field({**PASSWORD_FIELD, "editable": False}, vault_with(_LABEL, password=_SECRET))

    [entry] = get_audit_entries()
    assert (entry.decision, entry.reason) == ("CREDENTIAL_FILL_DENY", not_editable_refusal(_LABEL))


@pytest.mark.asyncio
async def test_a_label_missing_from_the_vault_is_audited_without_any_secret() -> None:
    reset_audit_log()

    with pytest.raises(ValueError):
        await _fill_password_field(PASSWORD_FIELD, CredentialVault())

    [entry] = get_audit_entries()
    assert entry.decision == "CREDENTIAL_FILL_DENY"
    assert _SECRET not in entry.reason
