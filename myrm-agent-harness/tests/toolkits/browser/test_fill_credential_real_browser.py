"""Real-Chromium check of where fill_credential types a vault secret.

A login password goes only into a password field and a TOTP code only into a one-time-code field; a new-password field
never takes a saved login. A credential goes only into the origin it is bound to: a frame of another site, a subdomain
and a sandboxed frame are refused, and so is a credential with no binding. A disabled, read-only or hidden field takes
no secret. A refusal comes before the vault is read, and it names the label, never the secret. Run with:
`pytest -m integration tests/toolkits/browser/test_fill_credential_real_browser.py`.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from patchright.async_api import Page
from patchright.async_api import TimeoutError as PlaywrightTimeoutError

from myrm_agent_harness.core.security.audit import get_audit_entries, reset_audit_log
from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.session import interactor_ref_action_mixin
from myrm_agent_harness.toolkits.browser.session.credential_target import (
    WRITE_SECRET_AT_ORIGIN_JS,
    not_editable_refusal,
    unbound_refusal,
    wrong_site_refusal,
)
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
# The fake hosts answer over http, which CredentialBinding.of refuses for a remote host (test_credential_binding.py covers
# that rule), so the binding holds the origin the pages report.
_SITE = CredentialBinding(origin="http://main.example")
# A value-tracking input, as React keeps one: the tracker records each value set through the element's own setter. A write
# that goes through that setter leaves the tracker equal to the field, so the input event is ignored; only a write that
# bypasses the setter reaches the page's state, as a keystroke does.
_VALUE_TRACKING_INPUT = """() => {
  const el = document.querySelector('input');
  const native = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
  let tracked = el.value;
  Object.defineProperty(el, 'value', {
    configurable: true,
    get() { return native.get.call(this); },
    set(value) { tracked = String(value); native.set.call(this, value); },
  });
  window.__state = '';
  el.addEventListener('input', () => {
    if (el.value !== tracked) {
      tracked = el.value;
      window.__state = el.value;
    }
  });
}"""


def _vault(binding: CredentialBinding = _SITE) -> MagicMock:
    vault = MagicMock()
    vault.binding_of.return_value = binding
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


async def _field_value(page: Page, selector: str) -> str:
    """The value of the one field the selector finds, in the page or in whichever of its frames holds it."""
    for frame in page.frames:
        field = frame.locator(selector)
        if await field.count():
            return await field.input_value()
    raise AssertionError(f"no field matches {selector!r}")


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


@pytest.mark.parametrize(
    "url",
    [
        "http://main.example/nest?field=password",  # the field sits in a frame of another site
        "http://sub.main.example/login?field=password",  # a subdomain is another origin
        "http://main.example/sandbox?field=password",  # a sandboxed frame has an opaque origin
    ],
)
async def test_a_secret_is_refused_on_a_field_of_another_origin_before_the_vault_is_read(url: str) -> None:
    async with iframe_session() as (session, page):
        await session.navigate(url)
        ref = await _field_ref(session, "password")
        vault = _vault()

        with patch(_VAULT, return_value=vault), pytest.raises(ValueError) as refused:
            await session.interact("fill_credential", ref, "github-password")

        assert str(refused.value) == wrong_site_refusal("github-password")
        vault.get_password.assert_not_called()
        assert await _field_value(page, FIELD_KINDS["password"].selector) == ""


async def test_a_credential_with_no_bound_site_is_refused_before_the_vault_is_read() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=password")
        ref = await _field_ref(session, "password")
        vault = _vault(binding=CredentialBinding())

        with patch(_VAULT, return_value=vault), pytest.raises(ValueError) as refused:
            await session.interact("fill_credential", ref, "github-password")

        assert str(refused.value) == unbound_refusal("github-password")
        vault.get_password.assert_not_called()
        assert await page.locator(FIELD_KINDS["password"].selector).input_value() == ""


@pytest.mark.parametrize(
    ("origin", "outcome"), [("http://main.example", "filled"), ("http://first.example", "wrong_origin")]
)
async def test_the_in_page_write_goes_only_where_the_origin_matches(origin: str, outcome: str) -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=password")
        field = page.locator(FIELD_KINDS["password"].selector)

        assert await field.evaluate(WRITE_SECRET_AT_ORIGIN_JS, {"origin": origin, "secret": _PASSWORD}) == outcome
        assert await field.input_value() == (_PASSWORD if outcome == "filled" else "")


async def test_the_in_page_write_checks_the_frame_the_field_is_in_not_the_top_page() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/nest?field=password")
        field = page.frame_locator("iframe").locator(FIELD_KINDS["password"].selector)

        assert (
            await field.evaluate(WRITE_SECRET_AT_ORIGIN_JS, {"origin": "http://main.example", "secret": _PASSWORD})
            == "wrong_origin"
        )
        assert await field.input_value() == ""


@pytest.mark.parametrize(
    "setup",
    [
        "el => { el.disabled = true; }",
        "el => { el.readOnly = true; }",
        "el => { const fieldset = document.createElement('fieldset'); fieldset.disabled = true;"
        " el.before(fieldset); fieldset.append(el); }",
    ],
    ids=["disabled", "read-only", "inside-disabled-fieldset"],
)
async def test_a_disabled_or_read_only_field_takes_no_secret(setup: str) -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=password")
        ref = await _field_ref(session, "password")
        field = page.locator(FIELD_KINDS["password"].selector)
        await field.evaluate(setup)
        vault = _vault()

        with patch(_VAULT, return_value=vault), pytest.raises(ValueError) as refused:
            await session.interact("fill_credential", ref, "github-password")

        assert str(refused.value) == not_editable_refusal("github-password")
        assert _PASSWORD not in str(refused.value)
        vault.get_password.assert_not_called()
        assert await field.input_value() == ""


async def test_the_in_page_write_takes_no_value_into_a_field_that_became_read_only() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=password")
        field = page.locator(FIELD_KINDS["password"].selector)
        await field.evaluate("el => { el.readOnly = true; }")

        outcome = await field.evaluate(
            WRITE_SECRET_AT_ORIGIN_JS, {"origin": "http://main.example", "secret": _PASSWORD}
        )

        assert outcome == "not_editable"
        assert await field.input_value() == ""


async def test_a_hidden_field_is_not_written_out_of_sight(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(interactor_ref_action_mixin, "INTERACTION_TIMEOUT_MS", 500)
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=password")
        ref = await _field_ref(session, "password")
        field = page.locator(FIELD_KINDS["password"].selector)
        await field.evaluate("el => { el.style.display = 'none'; }")
        vault = _vault()

        with patch(_VAULT, return_value=vault), pytest.raises(PlaywrightTimeoutError):
            await session.interact("fill_credential", ref, "github-password")

        vault.get_password.assert_not_called()
        assert await field.input_value() == ""


async def test_a_value_tracking_input_takes_the_secret_as_a_keystroke_would() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login?field=password")
        ref = await _field_ref(session, "password")
        await page.evaluate(_VALUE_TRACKING_INPUT)

        with patch(_VAULT, return_value=_vault()):
            await session.interact("fill_credential", ref, "github-password")

        assert await page.evaluate("() => window.__state") == _PASSWORD
        assert await page.locator(FIELD_KINDS["password"].selector).input_value() == _PASSWORD


async def test_a_write_is_audited_by_label_and_the_secret_is_in_no_record() -> None:
    async with iframe_session() as (session, _page):
        await session.navigate("http://main.example/login?field=password")
        ref = await _field_ref(session, "password")
        reset_audit_log()

        with patch(_VAULT, return_value=_vault()):
            await session.interact("fill_credential", ref, "github-password")

        filled = [entry.reason for entry in get_audit_entries() if entry.decision == "CREDENTIAL_FILLED"]
        assert filled == [f"Filled credential 'github-password' into {ref} of http://main.example"]
        assert all(_PASSWORD not in entry.reason for entry in get_audit_entries())


async def test_a_refused_write_is_audited_by_label_and_the_secret_is_in_no_record() -> None:
    async with iframe_session() as (session, _page):
        await session.navigate("http://main.example/nest?field=password")
        ref = await _field_ref(session, "password")
        reset_audit_log()

        with patch(_VAULT, return_value=_vault()), pytest.raises(ValueError):
            await session.interact("fill_credential", ref, "github-password")

        denied = [entry.reason for entry in get_audit_entries() if entry.decision == "CREDENTIAL_FILL_DENY"]
        assert denied == [wrong_site_refusal("github-password")]
        assert all(_PASSWORD not in entry.reason for entry in get_audit_entries())
