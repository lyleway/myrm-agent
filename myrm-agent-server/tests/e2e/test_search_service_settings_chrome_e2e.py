"""Chrome E2E: the search settings page on the real stack, with a provider that refuses its key and a real provider list.

Run:
  ./myrm-dev test --detach -m chrome_e2e <this file>::<node>

What the jsdom suites can only show against a stubbed server is walked here on the real page, API and verify route.

test_search_card_enables_a_refused_key_without_a_stray_zero
  C1 - A saved, disabled Brave config whose stored latency is 0 (a check that measured nothing) offers Enable and draws no
       bare ``0`` where a latency would go.
  C2 - Enable runs the real verify route: the provider, which turns every request away (HTTP 422), is asked with the
       saved key.
  C3 - The card explains the refusal and switches to Enabled, and the page raises no error toast (the card already says it).
  C4 - The server stores the config as enabled, and after a reload the card is still Enabled with no bare ``0``.

test_search_dialog_offers_the_real_provider_list_and_unlocks_its_actions
  D1 - Add Config opens the dialog and, once the provider list has been read from the server, drops its loading line.
  D2 - A provider that only the server's list carries (the built-in fallback list has no Volcengine Doubao) can be
       picked, so the list came from the real API.
  D3 - With the key typed that the provider needs, Validate and Save are enabled; without it Save stays disabled.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import fetch_config_value, put_config_value  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_settings_subroute,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_for_state,
    warm_ui_route,
)
from tests.support.search_provider_standins import KEY, RefusingSearchProvider  # noqa: E402

_SEARCH_PATH = "/settings/search"
_CONFIG_NAME = "E2E Refused Brave"
_EMPTY_SETTING: dict[str, object] = {"searchServiceConfigs": []}

_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""

# The card is found by the name the config was saved with. ``bodyLength`` in every probe keeps wait_for_state from reading
# the page as blank and healing it through a reload that would wipe the card's state.
_CARD_JS = """const heading = Array.from(document.querySelectorAll('h3')).find((el) =>
    (el.textContent || '').includes('__NAME__'),
  );
  const card = heading ? heading.closest('[class*="rounded-xl"][class*="border"]') : null;""".replace("__NAME__", _CONFIG_NAME)

_CLICK_ENABLE_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  __CARD__
  if (!card) return { ready: false, reason: 'no-card', bodyLength };
  const enable = Array.from(card.querySelectorAll('button')).find(
    (btn) => /^(Enable|启用)$/.test((btn.textContent || '').trim()) && !btn.disabled,
  );
  if (!enable) return { ready: false, reason: 'no-enable-button', bodyLength, cardText: (card.innerText || '').slice(0, 300) };
  enable.click();
  return { ready: true, bodyLength };
})()""".replace("__CARD__", _CARD_JS)

# What the card and the page show: whether it reads Enabled, the refusal in words, every text node that is only a "0", and
# every error or warning toast (the form that asked shows a refusal beside itself, so a toast would only repeat it). The
# refusal lives in the card's own state, so only the probe that follows Enable waits for it; a reloaded page starts without it.
_CARD_STATE_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  __CARD__
  if (!card) return { ready: false, reason: 'no-card', bodyLength };
  const text = card.innerText || '';
  const enabled = Array.from(card.querySelectorAll('span')).some((el) => /^(Enabled|已启用)$/.test((el.textContent || '').trim()));
  const refused = /rejected this API key|拒绝了这个 API Key/.test(text);
  const strayZeros = [];
  const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if ((node.nodeValue || '').trim() === '0') strayZeros.push(node.parentElement ? node.parentElement.tagName : 'none');
  }
  const toasts = Array.from(document.querySelectorAll('[data-sonner-toast][data-type="error"], [data-sonner-toast][data-type="warning"]')).map(
    (el) => (el.textContent || '').trim().slice(0, 120),
  );
  return { ready: __READY__, enabled, refused, strayZeros, toasts, cardText: text.slice(0, 300), bodyLength };
})()""".replace("__CARD__", _CARD_JS)
_CARD_SHOWN_JS = _CARD_STATE_JS.replace("__READY__", "true")
_ENABLED_AND_REFUSED_JS = _CARD_STATE_JS.replace("__READY__", "enabled && refused")
_ENABLED_JS = _CARD_STATE_JS.replace("__READY__", "enabled")

_CLICK_ADD_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const add = Array.from(document.querySelectorAll('button')).find(
    (btn) =>
      /^(Add First Config|Add Config|添加第一个配置|添加配置)$/.test((btn.textContent || '').trim()) &&
      btn.offsetParent !== null &&
      !btn.disabled,
  );
  if (!add) return { ready: false, reason: 'no-add-button', bodyLength };
  add.click();
  return { ready: true, bodyLength };
})()"""

# The dialog is the overlay that carries the Validate button. A provider that needs a key gets one typed in, the way a
# user would, and the buttons are read before and after it.
_DIALOG_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const dialog = Array.from(document.querySelectorAll('div.fixed.inset-0')).find((el) =>
    Array.from(el.querySelectorAll('button')).some((btn) => /^(Validate|验证)$/.test((btn.textContent || '').trim())),
  );
  if (!dialog) return { ready: false, reason: 'no-dialog', bodyLength };
  if (/Loading search providers|正在加载搜索服务商/.test(dialog.innerText || '')) {
    return { ready: false, reason: 'providers-loading', bodyLength };
  }
  const find = (label) =>
    Array.from(dialog.querySelectorAll('button')).find((btn) => label.test((btn.textContent || '').trim()));
  const validate = find(/^(Validate|验证)$/);
  const save = find(/^(Save|保存)$/);
  if (!validate || !save) return { ready: false, reason: 'buttons-missing', bodyLength };
  const key = dialog.querySelector('input[type="password"]');
  if (key && !key.value) {
    window.__e2e_before_key__ = { validateDisabled: validate.disabled, saveDisabled: save.disabled };
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(key, 'e2e-placeholder-key');
    key.dispatchEvent(new Event('input', { bubbles: true }));
    return { ready: false, reason: 'typed-key', bodyLength };
  }
  return {
    ready: !validate.disabled && !save.disabled,
    hasKeyField: !!key,
    before: window.__e2e_before_key__ || null,
    validateDisabled: validate.disabled,
    saveDisabled: save.disabled,
    bodyLength,
  };
})()"""

# The provider menu is the first full-width select trigger in the dialog.
_OPEN_MENU_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const dialog = Array.from(document.querySelectorAll('div.fixed.inset-0')).find((el) =>
    Array.from(el.querySelectorAll('button')).some((btn) => /^(Validate|验证)$/.test((btn.textContent || '').trim())),
  );
  const trigger = dialog ? dialog.querySelector('button.w-full.justify-between') : null;
  if (!trigger) return { ready: false, reason: 'no-provider-trigger', bodyLength };
  trigger.click();
  return { ready: true, bodyLength };
})()"""

_MANIFEST_OPTION_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const options = Array.from(document.querySelectorAll('div.absolute.z-50 button'));
  const manifestOnly = options.filter((btn) => /Volcengine Doubao|火山引擎 · 豆包搜索/.test(btn.textContent || ''));
  return {
    ready: manifestOnly.length === 1,
    options: options.map((btn) => (btn.textContent || '').trim()),
    bodyLength,
  };
})()"""


def _stored_config(api_url: str, config_id: str) -> dict[str, object] | None:
    configs = fetch_config_value("searchServices", api_url=api_url).get("searchServiceConfigs")
    if not isinstance(configs, list):
        return None
    return next((item for item in configs if isinstance(item, dict) and item.get("id") == config_id), None)


def _wait_stored_enabled(api_url: str, config_id: str, *, timeout_sec: float = 60.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    stored = _stored_config(api_url, config_id)
    while not (stored and stored.get("enabled") is True):
        assert time.monotonic() < deadline, f"the server never stored the config as enabled: {stored}"
        time.sleep(0.5)
        stored = _stored_config(api_url, config_id)
    return stored


def _probe(client: ChromeMcpClient, page: McpPage, script: str, *, timeout_sec: float = 90.0) -> dict[str, object]:
    return wait_for_state(client, page, script, timeout_sec=_warm_ui_parallel_wait_sec(timeout_sec))


def _assert_card_is_quiet(state: dict[str, object], *, enabled: bool, when: str) -> None:
    detail = json.dumps(state, ensure_ascii=False)
    assert state.get("enabled") is enabled, f"the card must read {'Enabled' if enabled else 'Enable'} {when}: {detail}"
    assert state.get("strayZeros") == [], f"the card must draw no bare 0 {when}: {detail}"
    assert state.get("toasts") == [], f"the page must raise no error toast {when}: {detail}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_search_card_enables_a_refused_key_without_a_stray_zero() -> None:
    """A stored latency of 0 draws nothing; a key the provider refuses still enables the card, and the card says why."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    backup = fetch_config_value("searchServices", api_url=api_url)

    with RefusingSearchProvider() as provider:
        config = {**provider.config(1), "enabled": False, "name": _CONFIG_NAME, "latency": 0}
        config_id = str(config["id"])
        try:
            put_config_value("searchServices", {"searchServiceConfigs": [config]}, api_url=api_url)
            warm_ui_route(_SEARCH_PATH)
            with open_settings_subroute(_SEARCH_PATH, timeout_ms=120_000) as (client, page):
                client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
                dismiss_blocking_modals(client, page)

                # C1: the card offers Enable and draws nothing for the stored latency of 0.
                _assert_card_is_quiet(_probe(client, page, _CARD_SHOWN_JS), enabled=False, when="before Enable")

                # C2 - C3: Enable asks the provider; the refusal is explained on the card, which now reads Enabled.
                # (``_probe`` only returns once the card shows both, so a missing refusal surfaces as a timeout with the card text.)
                _probe(client, page, _CLICK_ENABLE_JS)
                _assert_card_is_quiet(_probe(client, page, _ENABLED_AND_REFUSED_JS), enabled=True, when="after Enable")
                assert provider.tokens, "the verify route never reached the provider"
                assert set(provider.tokens) == {KEY}, f"the provider must only see the saved key: {provider.tokens}"

                # C4: the server keeps it enabled, and a reloaded page shows the same.
                stored = _wait_stored_enabled(api_url, config_id)
                assert stored.get("search_service") == "brave" and stored.get("api_base") == provider.url, stored
                reload_mcp_page(client, page, target_url=f"{get_e2e_ui_url().rstrip('/')}{_SEARCH_PATH}", timeout_ms=90_000)
                dismiss_blocking_modals(client, page)
                _assert_card_is_quiet(_probe(client, page, _ENABLED_JS), enabled=True, when="after a reload")
        finally:
            put_config_value("searchServices", backup or _EMPTY_SETTING, api_url=api_url)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_search_dialog_offers_the_real_provider_list_and_unlocks_its_actions() -> None:
    """The Add dialog reads the server's provider list, offers a provider only that list has, and unlocks Validate and Save."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    backup = fetch_config_value("searchServices", api_url=api_url)

    try:
        put_config_value("searchServices", _EMPTY_SETTING, api_url=api_url)
        warm_ui_route(_SEARCH_PATH)
        with open_settings_subroute(_SEARCH_PATH, timeout_ms=120_000) as (client, page):
            client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
            dismiss_blocking_modals(client, page)

            # D1: the dialog opens and leaves its loading line behind.
            _probe(client, page, _CLICK_ADD_JS)
            dialog = _probe(client, page, _DIALOG_JS)
            detail = json.dumps(dialog, ensure_ascii=False)

            # D3: a provider that needs a key keeps Save locked until it has one; then both actions unlock.
            if dialog.get("hasKeyField") is True:
                before = dialog.get("before")
                assert isinstance(before, dict) and before.get("saveDisabled") is True, f"Save must wait for the key: {detail}"
            assert dialog.get("validateDisabled") is False and dialog.get("saveDisabled") is False, detail

            # D2: the menu lists a provider that only the server's list carries (``_probe`` returns once exactly one is there).
            _probe(client, page, _OPEN_MENU_JS)
            menu = _probe(client, page, _MANIFEST_OPTION_JS)
            options = menu.get("options")
            assert isinstance(options, list) and len(options) >= 5, json.dumps(menu, ensure_ascii=False)
    finally:
        put_config_value("searchServices", backup or _EMPTY_SETTING, api_url=api_url)
