"""Tests BrowserSessionPageMixin.evaluate: the approval guard, the domain allowlist and the saved-login origins."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.core.security.audit import get_audit_entries, reset_audit_log
from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import CredentialVault
from myrm_agent_harness.toolkits.browser.domain_filter import DomainAllowlist
from myrm_agent_harness.toolkits.browser.domain_filter.agent_world import agent_world_expression
from myrm_agent_harness.toolkits.browser.domain_filter.context_lists import DomainListPolicy, bind_domain_lists
from myrm_agent_harness.toolkits.browser.session.browser_session_page_mixin import (
    BrowserSessionPageMixin,
)
from myrm_agent_harness.toolkits.browser.session.credential_target import scripting_refusal

VAULT_GETTER = "myrm_agent_harness.toolkits.browser.session.browser_session_page_mixin.get_global_credential_vault"
GUARD = "myrm_agent_harness.toolkits.browser.tools.semantic_dom_hitl.enforce_js_eval_guard"
TOKEN_FACTORY = "myrm_agent_harness.toolkits.browser.session.browser_session_page_mixin.secrets.token_hex"
BANK = "https://bank.example"
PAGE_URL = "https://example.test/start"
TOKEN = "refusal-token"


class _EvalSession(BrowserSessionPageMixin):
    async def _ensure_components(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _no_saved_logins() -> object:
    """No saved login is bound unless a test binds one, so the global vault never leaks into these tests."""
    with patch(VAULT_GETTER, return_value=CredentialVault()):
        yield


def _bound_to(origin: str) -> CredentialVault:
    vault = CredentialVault()
    vault.add_credential(
        "bank-password", binding=CredentialBinding.of(origin=origin, desktop_app_id=None), password="x"
    )
    return vault


def _session_on(url: str, evaluate_result: object = 42) -> tuple[_EvalSession, MagicMock]:
    page = MagicMock()
    page.url = url
    page.evaluate = AsyncMock(return_value=evaluate_result)
    session = _EvalSession()
    session._tab_controller = MagicMock()
    session._tab_controller.get_active_page.return_value = page
    return session, page


@pytest.mark.asyncio
async def test_evaluate_returns_guard_block_without_page_evaluate() -> None:
    session, page = _session_on(PAGE_URL)

    with patch(GUARD, new=AsyncMock(return_value="[BLOCKED] rejected")) as guard_mock:
        result = await session.evaluate("document.forms[0].submit()")

    assert result == "[BLOCKED] rejected"
    guard_mock.assert_awaited_once_with(
        session=session,
        tool_name="browser_manage_tool",
        expression="document.forms[0].submit()",
    )
    page.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_evaluate_runs_page_evaluate_when_guard_passes() -> None:
    session, page = _session_on(PAGE_URL, evaluate_result=42)

    with patch(GUARD, new=AsyncMock(return_value=None)):
        result = await session.evaluate("document.title")

    assert result == "42"
    page.evaluate.assert_awaited_once_with("document.title")


@pytest.mark.asyncio
async def test_evaluate_runs_the_expression_behind_the_contexts_allowlist_after_the_guard_saw_the_original() -> None:
    session, page = _session_on(PAGE_URL, evaluate_result=42)
    bind_domain_lists(page.context, DomainListPolicy(DomainAllowlist.from_strings(("example.com",))))

    with patch(GUARD, new=AsyncMock(return_value=None)) as guard_mock:
        result = await session.evaluate("document.title")

    assert result == "42"
    assert guard_mock.await_args.kwargs["expression"] == "document.title"
    ((handed_to_page,), _) = page.evaluate.await_args
    assert handed_to_page == agent_world_expression(page.context, "document.title")
    assert handed_to_page != "document.title"


@pytest.mark.asyncio
async def test_evaluate_refuses_a_page_of_a_bound_website_before_the_guard_asks_anyone() -> None:
    session, page = _session_on(f"{BANK}/account")
    reset_audit_log()

    with (
        patch(VAULT_GETTER, return_value=_bound_to(BANK)),
        patch(GUARD, new=AsyncMock(return_value=None)) as guard_mock,
    ):
        result = await session.evaluate("document.cookie")

    assert result == scripting_refusal()
    guard_mock.assert_not_awaited()
    page.evaluate.assert_not_awaited()
    assert [(entry.tool_name, entry.decision) for entry in get_audit_entries()] == [
        ("browser_manage_tool", "CREDENTIAL_EVAL_DENY")
    ]


@pytest.mark.asyncio
async def test_evaluate_refuses_in_the_page_when_the_page_moved_onto_a_bound_website_during_the_guard() -> None:
    session, page = _session_on(PAGE_URL, evaluate_result=TOKEN)
    reset_audit_log()

    with (
        patch(VAULT_GETTER, return_value=_bound_to(BANK)),
        patch(GUARD, new=AsyncMock(return_value=None)),
        patch(TOKEN_FACTORY, return_value=TOKEN),
    ):
        result = await session.evaluate("document.title")

    assert result == scripting_refusal()
    (handed_to_page,), _ = page.evaluate.await_args
    assert handed_to_page == agent_world_expression(
        page.context, "document.title", refused_origins=frozenset({BANK}), refusal_token=TOKEN
    )
    assert [entry.decision for entry in get_audit_entries()] == ["CREDENTIAL_EVAL_DENY"]


@pytest.mark.asyncio
async def test_evaluate_on_another_website_runs_behind_the_saved_login_check() -> None:
    session, page = _session_on(PAGE_URL, evaluate_result=42)

    with (
        patch(VAULT_GETTER, return_value=_bound_to(BANK)),
        patch(GUARD, new=AsyncMock(return_value=None)),
        patch(TOKEN_FACTORY, return_value=TOKEN),
    ):
        result = await session.evaluate("document.title")

    assert result == "42"
    (handed_to_page,), _ = page.evaluate.await_args
    assert handed_to_page == agent_world_expression(
        page.context, "document.title", refused_origins=frozenset({BANK}), refusal_token=TOKEN
    )


@pytest.mark.asyncio
async def test_evaluate_without_saved_logins_hands_the_text_over_as_written() -> None:
    session, page = _session_on(PAGE_URL, evaluate_result=42)

    with patch(GUARD, new=AsyncMock(return_value=None)):
        await session.evaluate("document.title")

    page.evaluate.assert_awaited_once_with("document.title")
