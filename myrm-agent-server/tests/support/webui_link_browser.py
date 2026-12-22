"""How a person and a link's recipient drive the WebUI Settings, login and setup pages in a real browser, and how the test reads back what they were told.

Everything here is a step of the WebUI entry-link Chrome E2E tests (`tests/e2e/test_webui_login_link_chrome_e2e.py`): the
admin works in Settings > System, the recipient on the login and setup pages, and the backend's state is read through the
product's own `/webui/auth` API.

What a page was told is read from the Resource Timing entry of its own request, which only a same-origin request exposes:
the isolated runtime reaches its API through the UI origin. The Settings page copies the entry link through
`navigator.clipboard` once its document has focus; a recorder stands in for both, so the test reads the link the user would
paste. The Settings code that copies it is untouched.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import cast

import httpx

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    guarded_httpx_request,
    navigate_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)

USERNAME = "admin"
PASSWORD = "Str0ng!Pass-1"
NEW_PASSWORD = "Str0ng!Pass-2"
PAGE_WAIT_SEC = 120.0
# What the setup page shows when it is given a link that is no longer good (the backend's own wording, not translated).
STALE_LINK_REFUSAL = "Invalid or expired setup token"

_LOCALES_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "locales"
_LOCALES = ("en", "zh")

# Raw text nodes outside script/style: `innerText` would apply CSS casing, `textContent` would include the inline payload
# scripts that carry every translation string.
_VISIBLE_TEXT_JS = """const visibleText = () => {
  const skipped = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE']);
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) =>
      node.parentElement && !skipped.has(node.parentElement.tagName) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT,
  });
  const texts = [];
  while (walker.nextNode()) texts.push(walker.currentNode.nodeValue);
  return texts.join(' ');
};"""

# React 19 controlled inputs only see a value set through the native setter plus an input event.
_SET_VALUE_JS = """const setValue = (input, value) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, value);
  input.dispatchEvent(new InputEvent('input', { bubbles: true, data: value }));
};"""

_RECORD_CLIPBOARD_JS = """(() => {
  window.__copiedLinks = [];
  document.hasFocus = () => true;
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: async (text) => { window.__copiedLinks.push(text); } },
  });
  return { ready: true };
})()"""

_COPIED_LINK_JS = """(() => {
  const copied = window.__copiedLinks || [];
  return { ready: copied.length > 0, copied, origin: location.origin };
})()"""

_PAGE_ORIGIN_JS = "(() => ({ ready: true, origin: location.origin }))()"

_SETUP_ERROR_JS = """(() => {
  const message = Array.from(document.querySelectorAll('p')).find((p) => p.className.includes('text-destructive-text'));
  return { ready: Boolean(message), error: message ? message.textContent.trim() : '', pathname: location.pathname };
})()"""

_APP_SHELL_JS = """(() => ({
  ready: !location.pathname.startsWith('/auth') && !!document.querySelector('[data-testid="app-layout"]'),
  pathname: location.pathname,
}))()"""


@cache
def _system_strings(locale: str) -> dict[str, object]:
    texts = cast(
        dict[str, dict[str, dict[str, object]]], json.loads((_LOCALES_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    )
    return texts["settings"]["system"]


def locale_values(*path: str) -> list[str]:
    """The string at `settings.system.<path>` in every shipped locale: the page shows the one of the user's locale."""
    values: list[str] = []
    for locale in _LOCALES:
        node: object = _system_strings(locale)
        for part in path:
            node = cast(dict[str, object], node)[part]
        values.append(str(node))
    return values


def _settings_text_js(strings: Sequence[str]) -> str:
    """Ready once Settings shows one of the strings."""
    candidates = json.dumps(list(strings), ensure_ascii=False)
    return f"""(() => {{
  {_VISIBLE_TEXT_JS}
  const text = visibleText();
  return {{ ready: {candidates}.some((candidate) => text.includes(candidate)) }};
}})()"""


def wait_for_text(browser: ChromeMcpClient, page: McpPage, *strings: str) -> None:
    """Wait until the page shows one of the strings; what the backend says is not translated, so it is looked for as it is."""
    wait_for_state(browser, page, _settings_text_js(strings), timeout_sec=PAGE_WAIT_SEC)


def warm_routes(api_url: str, *routes: str) -> None:
    """Routes compile on first request: warm them, and mark onboarding done, before the browser opens one."""
    prepare_e2e_ui_session(api_url)
    for route in routes:
        warm_ui_route(route)
    warm_ui_route("/settings/system", timeout_sec=_warm_ui_parallel_wait_sec(180.0))


def _response_status_js(path_suffix: str) -> str:
    """The status the page's own request to `…<path_suffix>` got; ready once that request has completed."""
    return f"""(() => {{
  const entry = performance.getEntriesByType('resource').find((e) => e.name.endsWith({json.dumps(path_suffix)}));
  const status = entry ? entry.responseStatus : 0;
  return {{ ready: status > 0, requested: Boolean(entry), status, pathname: location.pathname }};
}})()"""


def _click_button_js(labels: Sequence[str] | None = None, selector: str = "button", label_attribute: str | None = None) -> str:
    """Clicks the first enabled element matching the selector and any label; not ready until there is one.

    A label is the element's text, or its `label_attribute`. The resource timeline is emptied first so that the answer to
    the click's request cannot fall off a full buffer.
    """
    return f"""(() => {{
  const labels = {json.dumps(list(labels) if labels else None, ensure_ascii=False)};
  const labelOf = (el) => ({json.dumps(label_attribute)} ? el.getAttribute({json.dumps(label_attribute)}) : el.textContent) || '';
  const button = Array.from(document.querySelectorAll({json.dumps(selector)})).find(
    (el) => !el.disabled && (!labels || labels.includes(labelOf(el).trim())),
  );
  if (!button) return {{ ready: false }};
  performance.clearResourceTimings();
  button.click();
  return {{ ready: true }};
}})()"""


def _fill_form_js(container_js: str, values: Sequence[str]) -> str:
    """Types the values, in order, into the inputs of the element `container_js` evaluates to.

    Not ready until that element holds exactly one enabled input per value, each already driven by React: the server-rendered
    form of a freshly opened page takes typed text into the DOM without the component's state ever seeing it.
    """
    return f"""(() => {{
  {_SET_VALUE_JS}
  const container = {container_js};
  const inputs = container ? Array.from(container.querySelectorAll('input')) : [];
  const hydrated = (input) => Object.keys(input).some((key) => key.startsWith('__reactProps$'));
  if (inputs.length !== {len(values)} || inputs.some((input) => input.disabled || !hydrated(input))) {{
    return {{ ready: false, inputs: inputs.length, hydrated: inputs.filter(hydrated).length }};
  }}
  {json.dumps(list(values))}.forEach((value, index) => setValue(inputs[index], value));
  return {{ ready: true }};
}})()"""


def auth_call(
    client: httpx.Client, api_url: str, method: str, path: str, *, expect: int = 200, **body: object
) -> dict[str, object]:
    """One WebUI auth API call on the admin's cookie jar; the backend must answer with the expected status."""
    response = cast(
        httpx.Response,
        guarded_httpx_request(client, method, f"{api_url}/webui/auth/{path}", json=body or None, timeout=30.0),
    )
    assert response.status_code == expect, f"{method} {path} answered {response.status_code}: {response.text[:300]}"
    payload = response.json()
    assert isinstance(payload, dict), payload
    return payload


def admin_configured(client: httpx.Client, api_url: str) -> bool:
    return auth_call(client, api_url, "GET", "protection")["admin_configured"] is True


def issue_token(client: httpx.Client, api_url: str) -> str:
    token = auth_call(client, api_url, "POST", "generate-setup-token")["temp_token"]
    assert isinstance(token, str) and token, token
    return token


def sign_in_as_admin(client: httpx.Client, api_url: str) -> None:
    """Create the first admin as the setup page does, or sign in as the one an earlier run left on a persistent runtime."""
    if admin_configured(client, api_url):
        auth_call(client, api_url, "POST", "login", username=USERNAME, password=PASSWORD)
        return
    auth_call(client, api_url, "POST", "setup", temp_token=issue_token(client, api_url), username=USERNAME, password=PASSWORD)


def page_origin(browser: ChromeMcpClient, page: McpPage) -> str:
    origin = wait_for_state(browser, page, _PAGE_ORIGIN_JS, timeout_sec=PAGE_WAIT_SEC)["origin"]
    assert isinstance(origin, str) and origin, origin
    return origin


def wait_for_app(browser: ChromeMcpClient, page: McpPage) -> None:
    """The app shell is on screen, outside the auth pages."""
    wait_for_state(browser, page, _APP_SHELL_JS, timeout_sec=PAGE_WAIT_SEC)


def _response_status(browser: ChromeMcpClient, page: McpPage, path_suffix: str) -> int:
    state = wait_for_state(browser, page, _response_status_js(path_suffix), timeout_sec=PAGE_WAIT_SEC)
    status = state["status"]
    assert isinstance(status, int), state
    return status


def open_login_link(browser: ChromeMcpClient, page: McpPage, link: str) -> int:
    """Open a login link the way its recipient does; returns the status the page's token exchange got."""
    navigate_mcp_page(browser, page, link)
    return _response_status(browser, page, "/webui/auth/token-exchange")


def exchange_status(browser: ChromeMcpClient, page: McpPage, origin: str, token: str) -> int:
    """Open `/auth/login?token=` with a token the backend issued; returns the status the page's token exchange got."""
    return open_login_link(browser, page, f"{origin}/auth/login?token={token}")


def submit_setup_form(browser: ChromeMcpClient, page: McpPage, link: str, password: str) -> int:
    """Open a setup link, fill the form the way a person does, and submit it; returns the status the setup request got."""
    navigate_mcp_page(browser, page, link)
    fields = _fill_form_js("document.querySelector('form')", [USERNAME, password, password])
    wait_for_state(browser, page, fields, timeout_sec=PAGE_WAIT_SEC)
    wait_for_state(browser, page, _click_button_js(selector='form button[type="submit"]'), timeout_sec=PAGE_WAIT_SEC)
    return _response_status(browser, page, "/webui/auth/setup")


def setup_page_refusal(browser: ChromeMcpClient, page: McpPage) -> str:
    """The reason the setup page shows for refusing the submitted form."""
    refusal = wait_for_state(browser, page, _SETUP_ERROR_JS, timeout_sec=PAGE_WAIT_SEC)["error"]
    assert isinstance(refusal, str), refusal
    return refusal


def copy_entry_link(browser: ChromeMcpClient, page: McpPage, *, admin_exists: bool) -> tuple[str, str]:
    """Press Settings' copy button as it reads once an admin exists or before; returns the link it copied and the page's origin.

    The panel starts on its first-setup view and switches once the backend has answered, so the button is only pressed after
    a text that only the view of the requested state carries.
    """
    panel_text, button = ("description", "copyLoginLink") if admin_exists else ("notConfiguredHint", "copySetupLink")
    wait_for_state(browser, page, _settings_text_js(locale_values("webuiAccess", panel_text)), timeout_sec=PAGE_WAIT_SEC)
    wait_for_state(browser, page, _RECORD_CLIPBOARD_JS, timeout_sec=PAGE_WAIT_SEC)
    copy_labels = locale_values("webuiAccess", button)
    wait_for_state(browser, page, _click_button_js(copy_labels), timeout_sec=PAGE_WAIT_SEC)
    state = wait_for_state(browser, page, _COPIED_LINK_JS, timeout_sec=PAGE_WAIT_SEC)
    copied, origin = state["copied"], state["origin"]
    assert isinstance(copied, list) and len(copied) == 1 and isinstance(copied[0], str), state
    assert isinstance(origin, str), state
    return copied[0], origin


def _press_in_password_panel(browser: ChromeMcpClient, page: McpPage, passwords: Sequence[str], button: str, route: str) -> int:
    """Type into Settings' password panel (current, new, confirm), press one of its buttons; returns the status `route` got."""
    # The panel is the nearest `space-y-4` block around its current-password input; other Settings cards have inputs too.
    panel_js = "document.querySelector('input[autocomplete=\"current-password\"]')?.closest('.space-y-4')"
    wait_for_state(browser, page, _fill_form_js(panel_js, passwords), timeout_sec=PAGE_WAIT_SEC)
    wait_for_state(browser, page, _click_button_js(locale_values("webuiAccess", button)), timeout_sec=PAGE_WAIT_SEC)
    return _response_status(browser, page, f"/webui/auth/{route}")


def change_password_in_settings(browser: ChromeMcpClient, page: McpPage, current: str, new: str) -> int:
    """Fill and submit Settings' change-password form; returns the status the change request got."""
    return _press_in_password_panel(browser, page, [current, new, new], "changePassword", "change-password")


def disable_protection_in_settings(browser: ChromeMcpClient, page: McpPage, current: str) -> int:
    """Type the current password into Settings' password panel and press "Disable protection"; returns the status it got."""
    return _press_in_password_panel(browser, page, [current, "", ""], "disableProtection", "disable-protection")


def require_password_in_settings(browser: ChromeMcpClient, page: McpPage) -> int:
    """Switch Settings' "Require password" on; returns the status the page's protection update got."""
    switch_labels = locale_values("config", "requirePassword")
    switch_is_off = 'button[role="switch"][aria-checked="false"]'
    wait_for_state(
        browser, page, _click_button_js(switch_labels, switch_is_off, label_attribute="aria-label"), timeout_sec=PAGE_WAIT_SEC
    )
    return _response_status(browser, page, "/webui/auth/protection")
