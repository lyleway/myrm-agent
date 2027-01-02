"""Credential fills refused before the vault is read, or at the write when the page has moved on."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from patchright.async_api import Page

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import CredentialVault
from myrm_agent_harness.toolkits.browser.session.credential_target import (
    not_editable_refusal,
    unbound_refusal,
    wrong_site_refusal,
)
from myrm_agent_harness.toolkits.browser.session.humanize import INTERACTION_TIMEOUT_MS
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from tests.toolkits.browser._interactor_factory import make_interactor
from tests.toolkits.browser.interactor._credential_doubles import (
    PASSWORD_FIELD,
    VAULT_GETTER,
    assert_every_handle_disposed,
    field_element,
    field_locator,
    vault_with,
)


@pytest.mark.asyncio
async def test_interact_fill_credential_unbound_label_is_refused_before_the_vault_is_read() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})
    vault = CredentialVault()
    vault.add_credential("github-personal", binding=CredentialBinding(), password="secret123")

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(PASSWORD_FIELD)
        mock_resolve.return_value = field_locator(element)
        with (
            patch(VAULT_GETTER, return_value=vault),
            patch.object(CredentialVault, "get_password") as get_password,
            pytest.raises(ValueError) as refused,
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")

    assert str(refused.value) == unbound_refusal("github-personal")
    get_password.assert_not_called()
    element.evaluate.assert_called_once()


@pytest.mark.asyncio
async def test_interact_fill_credential_on_another_site_is_refused_before_the_vault_is_read() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element({**PASSWORD_FIELD, "origin": "https://other.example"})
        mock_resolve.return_value = field_locator(element)
        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal", password="secret123")),
            patch.object(CredentialVault, "get_password") as get_password,
            pytest.raises(ValueError) as refused,
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")

    assert str(refused.value) == wrong_site_refusal("github-personal")
    get_password.assert_not_called()
    element.evaluate.assert_called_once()


@pytest.mark.asyncio
async def test_interact_fill_credential_refuses_when_the_page_moves_before_the_write() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(PASSWORD_FIELD, outcome="wrong_origin")
        locator = field_locator(element)
        mock_resolve.return_value = locator
        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal", password="secret123")),
            pytest.raises(ValueError) as refused,
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")

    assert str(refused.value) == wrong_site_refusal("github-personal")
    assert_every_handle_disposed(element, locator)


@pytest.mark.asyncio
async def test_interact_fill_credential_refuses_a_disabled_or_read_only_field_before_the_vault_is_read() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element({**PASSWORD_FIELD, "editable": False})
        locator = field_locator(element)
        mock_resolve.return_value = locator
        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal", password="secret123")),
            patch.object(CredentialVault, "get_password") as get_password,
            pytest.raises(ValueError) as refused,
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")

    assert str(refused.value) == not_editable_refusal("github-personal")
    get_password.assert_not_called()
    element.evaluate.assert_called_once()
    assert_every_handle_disposed(element, locator)


@pytest.mark.asyncio
async def test_interact_fill_credential_refuses_a_field_that_turns_read_only_before_the_write() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(PASSWORD_FIELD, outcome="not_editable")
        locator = field_locator(element)
        mock_resolve.return_value = locator
        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal", password="secret123")),
            pytest.raises(ValueError) as refused,
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")

    assert str(refused.value) == not_editable_refusal("github-personal")
    assert_every_handle_disposed(element, locator)


@pytest.mark.asyncio
async def test_interact_fill_credential_waits_for_a_visible_field_before_reading_the_vault() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(PASSWORD_FIELD)
        element.wait_for_element_state.side_effect = TimeoutError("hidden")
        locator = field_locator(element)
        mock_resolve.return_value = locator
        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal", password="secret123")),
            patch.object(CredentialVault, "get_password") as get_password,
            pytest.raises(TimeoutError),
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")

    element.wait_for_element_state.assert_awaited_once_with("visible", timeout=INTERACTION_TIMEOUT_MS)
    get_password.assert_not_called()
    element.evaluate.assert_called_once()
    assert_every_handle_disposed(element, locator)
