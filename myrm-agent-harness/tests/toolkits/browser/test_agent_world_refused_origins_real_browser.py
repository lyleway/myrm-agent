"""Real-Chromium proof of the saved-login gate on the agent's JavaScript.

On a page of a website a saved login is bound to, the agent's script does not run: the evaluation answers the refusal
token, and ``BrowserSession.evaluate`` answers the refusal text. On any other page the gated expression answers as the
text does on its own, so the gate changes nothing there. Run with:
`pytest -m integration tests/toolkits/browser/test_agent_world_refused_origins_real_browser.py`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from patchright.async_api import Error as BrowserError
from patchright.async_api import Page

from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import CredentialVault
from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.domain_filter.agent_world import agent_world_expression
from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session.credential_target import scripting_refusal
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._session_persistence_support import loopback_server

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_VAULT = "myrm_agent_harness.toolkits.browser.session.browser_session_page_mixin.get_global_credential_vault"
_TOKEN = "refusal-token-for-the-test"
_ELSEWHERE = frozenset({"https://elsewhere.example"})
# Forms whose outcome the wrapper must not change: a value, a function, a promise, a declaration with whitespace around it,
# a strict directive, a thrown error and a syntax error.
_FORMS = (
    "document.title",
    "1 + 2",
    "() => document.title",
    "[1, 'two']",
    "({ a: 1 })",
    "Promise.resolve(7)",
    "'use strict'; (function () { return this === undefined; })()",
    "\n\t function () { return 'declared'; }",
    "throw new Error('boom')",
    "let = 1 +",
)


@pytest.fixture
async def session(browser_pool: GlobalBrowserPool) -> AsyncIterator[BrowserSession]:
    session = BrowserSession(
        browser_pool, ContextType.AGENT, context_key="refused-origins", allow_private_networks=True
    )
    yield session
    await session.close()


def _vault_bound_to(origin: str) -> CredentialVault:
    vault = CredentialVault()
    vault.add_credential(
        "bank-password", binding=CredentialBinding.of(origin=origin, desktop_app_id=None), password="secret"
    )
    return vault


async def _outcome(tab: Page, expression: str) -> str:
    try:
        return repr(await tab.evaluate(expression))
    except BrowserError as exc:
        return f"error: {str(exc).splitlines()[0]}"


async def test_the_agent_script_is_refused_on_a_bound_website_and_runs_on_another_page(session: BrowserSession) -> None:
    with loopback_server() as bound, loopback_server() as other:
        await session.new_tab(bound)
        with patch(_VAULT, return_value=_vault_bound_to(bound)):
            assert await session.evaluate("document.title") == scripting_refusal()

            await session.new_tab(other)
            assert await session.evaluate("1 + 2") == "3"


async def test_the_gate_answers_the_token_on_the_bound_page_and_the_text_does_not_run(session: BrowserSession) -> None:
    with loopback_server() as bound:
        await session.new_tab(bound)
        tab = session.get_active_page()
        expression = agent_world_expression(
            tab.context, "window.ran = true; 'ran'", refused_origins=frozenset({bound}), refusal_token=_TOKEN
        )

        assert await tab.evaluate(expression) == _TOKEN
        assert await tab.evaluate("window.ran === undefined") is True


async def test_on_a_page_the_gate_does_not_name_the_gated_expression_answers_as_the_text_does(
    session: BrowserSession,
) -> None:
    with loopback_server() as origin:
        await session.new_tab(origin)
        tab = session.get_active_page()
        differing: dict[str, tuple[str, str]] = {}
        for form in _FORMS:
            plain = await _outcome(tab, form)
            gated = await _outcome(
                tab,
                agent_world_expression(tab.context, form, refused_origins=_ELSEWHERE, refusal_token=_TOKEN),
            )
            if gated != plain:
                differing[form] = (plain, gated)

        assert differing == {}
