"""Real-Chromium check of the fields fill_credential types a vault secret into.

A login password goes only into a password field and a TOTP code only into a one-time-code field; a new-password field
never takes a saved login. A refused field is refused before the vault is read, and the refusal names the label, never
the secret. Run with: `pytest -m integration tests/toolkits/browser/test_fill_credential_real_browser.py`.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser import BrowserSession
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import FIELD_KINDS, iframe_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_VAULT = "myrm_agent_harness.core.security.credential_vault.get_global_credential_vault"
_PASSWORD = "s3cret-password"
_CODE = "123456"


def _vault() -> MagicMock:
    vault = MagicMock()
    vault.get_password.return_value = _PASSWORD
    vault.get_totp_token.return_value = _CODE
    return vault


async def _field_ref(session: BrowserSession, kind: str) -> str:
    """The snapshot ref of the one field the page shows, found by its accessible name."""
    result = await session.snapshot(diff=False)
    name = FIELD_KINDS[kind].name
    found = [ref for ref, info in result.refs.items() if info.name == name]
    assert len(found) == 1, f"no field named {name!r} among {dict(result.refs)}"
    return found[0]


@pytest.mark.parametrize(
    ("kind", "label", "typed"),
    [("password", "github-password", _PASSWORD), ("one-time-code", "github-totp", _CODE)],
)
async def test_a_secret_is_typed_into_the_field_kind_its_label_names(kind: str, label: str, typed: str) -> None:
    async with iframe_session() as (session, page):
        await session.navigate(f"http://main.example/login?field={kind}")
        ref = await _field_ref(session, kind)

        with patch(_VAULT, return_value=_vault()):
            await session.interact("fill_credential", ref, label)

        assert await page.locator(FIELD_KINDS[kind].selector).input_value() == typed


@pytest.mark.parametrize(
    ("kind", "label", "reason"),
    [
        ("one-time-code", "github-password", "the target is a one-time-code field"),
        ("password", "github-totp", "the target is not a one-time-code field"),
        ("new-password", "github-password", "the target is a new-password field"),
        ("new-password", "github-totp", "the target is a new-password field"),
        ("text", "github-password", "the target is not a password field"),
        ("named-text", "github-password", "the target is not a password field"),
    ],
)
async def test_a_field_the_label_may_not_take_is_refused_before_the_vault_is_read(
    kind: str, label: str, reason: str
) -> None:
    async with iframe_session() as (session, page):
        await session.navigate(f"http://main.example/login?field={kind}")
        ref = await _field_ref(session, kind)
        vault = _vault()

        with patch(_VAULT, return_value=vault), pytest.raises(ValueError) as refused:
            await session.interact("fill_credential", ref, label)

        message = str(refused.value)
        assert message.startswith(f"Refused to fill credential {label!r}: {reason}")
        assert _PASSWORD not in message
        assert _CODE not in message
        vault.get_password.assert_not_called()
        vault.get_totp_token.assert_not_called()
        assert await page.locator(FIELD_KINDS[kind].selector).input_value() == ""
