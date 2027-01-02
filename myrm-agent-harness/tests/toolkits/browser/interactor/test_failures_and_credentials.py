"""Interactor failure reporting and credential entry."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from patchright.async_api import Page

from myrm_agent_harness.core.security.credential_vault import CredentialVault
from myrm_agent_harness.toolkits.browser.session.credential_target import WRITE_SECRET_AT_ORIGIN_JS
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from tests.toolkits.browser._interactor_factory import make_interactor
from tests.toolkits.browser.interactor._credential_doubles import (
    OTP_FIELD,
    PAGE_ORIGIN,
    PASSWORD_FIELD,
    VAULT_GETTER,
    assert_every_handle_disposed,
    field_element,
    field_locator,
    vault_with,
)

# =============================================================================
# Failure reporting
# =============================================================================


@pytest.mark.asyncio
async def test_interact_exception_tab_closed():
    page = AsyncMock(spec=Page)
    page.is_closed.return_value = True
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    with (
        patch.object(page, "locator") as mock_resolve,
        patch("myrm_agent_harness.toolkits.browser.session.interactor.logger.warning") as mock_warn,
    ):
        mock_loc = AsyncMock()
        mock_loc.click.side_effect = Exception("TargetClosedError")
        mock_resolve.return_value = mock_loc

        res = await interactor.interact("click", "e0")

    assert "The browser tab was closed or detached" in res
    mock_warn.assert_called_once_with("Browser interaction target closed: TargetClosedError")


@pytest.mark.asyncio
async def test_a_tab_whose_state_cannot_be_read_is_taken_for_closed() -> None:
    page = AsyncMock(spec=Page)
    page.is_closed.side_effect = RuntimeError("connection lost")
    locator = AsyncMock()
    locator.click.side_effect = Exception("TargetClosedError")
    page.locator.return_value = locator
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    answer = await interactor.interact("click", "e0")

    assert "The browser tab was closed or detached" in answer


@pytest.mark.asyncio
async def test_a_tab_that_closes_while_the_ref_is_looked_up_is_answered_not_reported_as_a_missing_ref() -> None:
    page = AsyncMock(spec=Page)
    page.is_closed.return_value = True
    locator = AsyncMock()
    locator.wait_for.side_effect = Exception("Target page, context or browser has been closed")
    page.locator.return_value = locator
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    answer = await interactor.interact("click", "e0")

    assert "The browser tab was closed or detached" in answer
    assert interactor.metrics.total_failures == 0
    locator.click.assert_not_awaited()


@pytest.mark.asyncio
async def test_interact_target_closed_on_open_page_is_reraised_with_one_warning():
    page = AsyncMock(spec=Page)
    page.is_closed.return_value = False
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    with (
        patch.object(page, "locator") as mock_resolve,
        patch("myrm_agent_harness.toolkits.browser.session.interactor.logger.warning") as mock_warn,
    ):
        mock_loc = AsyncMock()
        mock_loc.click.side_effect = Exception("TargetClosedError")
        mock_resolve.return_value = mock_loc

        with pytest.raises(Exception, match="TargetClosedError"):
            await interactor.interact("click", "e0")

    mock_warn.assert_called_once_with("Browser interaction failed: %s", "TargetClosedError")


@pytest.mark.asyncio
async def test_interact_timeout_is_reraised_with_one_warning(mock_page: MagicMock, ref_info: RefInfo) -> None:
    """A timeout is logged once and re-raised for the caller, never answered as a message."""
    interactor = make_interactor(mock_page, {"e0": ref_info})
    locator = AsyncMock()
    locator.click.side_effect = Exception("Timeout 30000 ms exceeded")
    with (
        patch.object(mock_page, "locator", return_value=locator),
        patch("myrm_agent_harness.toolkits.browser.session.interactor.logger.warning") as mock_warn,
        pytest.raises(Exception, match="Timeout"),
    ):
        await interactor.interact("click", "e0", "")

    mock_warn.assert_called_once_with("Browser interaction failed: %s", "Timeout 30000 ms exceeded")


@pytest.mark.asyncio
async def test_interact_type_exception():
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    with patch.object(page, "locator") as mock_resolve:
        mock_loc = AsyncMock()
        mock_loc.get_attribute.side_effect = Exception("error")
        mock_resolve.return_value = mock_loc

        res = await interactor.interact("type", "e0", "test")
        assert "Typed 'test'" in res


@pytest.mark.asyncio
async def test_interact_fill_exception():
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="button", name="B")})

    with patch.object(page, "locator") as mock_resolve:
        mock_loc = AsyncMock()
        mock_loc.get_attribute.side_effect = Exception("error")
        mock_resolve.return_value = mock_loc

        res = await interactor.interact("fill", "e0", "test")
        assert "Filled" in res


# =============================================================================
# Credential entry
# =============================================================================


@pytest.mark.asyncio
async def test_interact_password_blocked():
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        mock_loc = AsyncMock()
        mock_loc.get_attribute.return_value = "password"
        mock_resolve.return_value = mock_loc

        with pytest.raises(
            ValueError,
            match="SecurityError: Plain text typing into a password field is strictly forbidden",
        ):
            await interactor.interact("type", "e0", "mysecret")

        with pytest.raises(
            ValueError,
            match="SecurityError: Plain text filling into a password field is strictly forbidden",
        ):
            await interactor.interact("fill", "e0", "mysecret")


@pytest.mark.asyncio
async def test_interact_fill_credential():
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(PASSWORD_FIELD)
        locator = field_locator(element)
        mock_resolve.return_value = locator

        with patch(VAULT_GETTER, return_value=vault_with("github-personal", password="secret123")):
            res = await interactor.interact("fill_credential", "e0", "github-personal")
            assert "Filled credential 'github-personal'" in res
            element.evaluate.assert_called_with(
                WRITE_SECRET_AT_ORIGIN_JS, {"origin": PAGE_ORIGIN, "secret": "secret123"}
            )
            assert_every_handle_disposed(element, locator)
            locator.evaluate.assert_not_called()
            locator.fill.assert_not_called()


@pytest.mark.asyncio
async def test_interact_fill_credential_totp():
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Code")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(OTP_FIELD)
        mock_resolve.return_value = field_locator(element)

        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal-totp", totp_seed="JBSWY3DPEHPK3PXP")),
            patch(
                "myrm_agent_harness.core.security.credential_vault.CredentialVault.get_totp_token",
                return_value="123456",
            ),
        ):
            res = await interactor.interact("fill_credential", "e0", "github-personal-totp")
            assert "Filled credential 'github-personal-totp'" in res
            element.evaluate.assert_called_with(WRITE_SECRET_AT_ORIGIN_JS, {"origin": PAGE_ORIGIN, "secret": "123456"})


@pytest.mark.asyncio
async def test_interact_fill_credential_vault_error(mock_page: MagicMock) -> None:
    """Vault lookup failure surfaces as a clear ValueError."""
    interactor = make_interactor(mock_page, {"e0": RefInfo(role="textbox", name="Code")})

    with patch.object(mock_page, "locator") as mock_resolve:
        mock_resolve.return_value = field_locator(field_element(PASSWORD_FIELD))
        with (
            patch(VAULT_GETTER, return_value=vault_with("github-personal", password="pw")),
            patch(
                "myrm_agent_harness.core.security.credential_vault.CredentialVault.get_password",
                side_effect=Exception("vault locked"),
            ),
            pytest.raises(ValueError, match="Failed to retrieve credential"),
        ):
            await interactor.interact("fill_credential", "e0", "github-personal")


@pytest.mark.asyncio
async def test_interact_fill_credential_label_not_in_the_vault_is_reported_as_such() -> None:
    page = AsyncMock(spec=Page)
    interactor = make_interactor(page, {"e0": RefInfo(role="textbox", name="Password")})

    with patch.object(page, "locator") as mock_resolve:
        element = field_element(PASSWORD_FIELD)
        mock_resolve.return_value = field_locator(element)
        with (
            patch(VAULT_GETTER, return_value=CredentialVault()),
            pytest.raises(ValueError) as refused,
        ):
            await interactor.interact("fill_credential", "e0", "missing-login")

    assert str(refused.value) == "Failed to retrieve credential for label 'missing-login': not found in vault"
    element.evaluate.assert_called_once()
