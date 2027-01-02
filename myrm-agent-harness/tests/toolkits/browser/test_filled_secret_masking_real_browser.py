"""Real-Chromium check that a value filled from a saved login is masked wherever the snapshot shows it.

A one-time code goes into a text box the browser does not take for a password, and the page then shows it as static text:
both are masked, so the model reads neither. A value the vault did not fill is left as the page shows it. Run with:
`pytest -m integration tests/toolkits/browser/test_filled_secret_masking_real_browser.py`.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.toolkits.browser import BrowserSession
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import FIELD_KINDS, iframe_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_VAULT = "myrm_agent_harness.core.security.credential_vault.get_global_credential_vault"
_CODE = "123456"
_MASK = '"[PASSWORD HIDDEN]"'
_SHOW_TEXT = (
    "(text) => { const shown = document.createElement('p'); shown.textContent = text; document.body.append(shown); }"
)


def _vault() -> MagicMock:
    vault = MagicMock()
    vault.binding_of.return_value = CredentialBinding(origin="http://main.example")
    vault.get_totp_token.return_value = _CODE
    return vault


async def _fill_one_time_code(session: BrowserSession) -> None:
    result = await session.snapshot(diff=False)
    name = FIELD_KINDS["one-time-code"].name
    [ref] = [ref for ref, info in result.refs.items() if info.name == name]
    with patch(_VAULT, return_value=_vault()):
        await session.interact("fill_credential", ref, "github-totp")


async def test_a_filled_code_is_masked_in_a_plain_text_box_and_where_the_page_shows_it() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=one-time-code")
        await _fill_one_time_code(session)
        await page.evaluate(_SHOW_TEXT, _CODE)

        tree = (await session.snapshot(diff=False)).aria_tree

        assert _CODE not in tree
        assert tree.count(_MASK) == 2


async def test_a_value_the_vault_did_not_fill_is_left_as_the_page_shows_it() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=one-time-code")
        await _fill_one_time_code(session)
        await page.evaluate(_SHOW_TEXT, "654321")

        tree = (await session.snapshot(diff=False)).aria_tree

        assert "654321" in tree
