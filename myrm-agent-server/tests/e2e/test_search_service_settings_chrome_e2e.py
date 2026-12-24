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
  D2 - A provider that only the server's list carries (the built-in fallback list has no Volcengine Doubao) is in the
       menu and can be picked, so the list came from the real API.
  D3 - That provider needs a key: Validate and Save stay locked until one is typed, then both unlock.

test_search_dialog_saves_keenable_and_shows_its_name
  K1 - The Add dialog offers Keenable from the server provider list, requiring an API key.
  K2 - Typing the real Keenable key unlocks Save; Save runs the real verify route and stores the Keenable config.
  K3 - The reloaded settings page names the stored config Keenable, using the live fallback display table.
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
from tests.support.test_secrets import resolve_test_env  # noqa: E402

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

# The dialog is the overlay that carries the Validate button; ``find`` picks one of its buttons by label.
_DIALOG_JS = """const dialog = Array.from(document.querySelectorAll('div.fixed.inset-0')).find((el) =>
    Array.from(el.querySelectorAll('button')).some((btn) => /^(Validate|验证)$/.test((btn.textContent || '').trim())),
  );
  const find = (label) =>
    dialog ? Array.from(dialog.querySelectorAll('button')).find((btn) => label.test((btn.textContent || '').trim())) : undefined;"""

_DIALOG_LOADED_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  __DIALOG__
  if (!dialog) return { ready: false, reason: 'no-dialog', bodyLength };
  const loading = /Loading search providers|正在加载搜索服务商/.test(dialog.innerText || '');
  return { ready: !loading, reason: loading ? 'providers-loading' : null, bodyLength };
})()""".replace("__DIALOG__", _DIALOG_JS)

# The provider menu is the first full-width select trigger in the dialog.
_OPEN_MENU_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  __DIALOG__
  const trigger = dialog ? dialog.querySelector('button.w-full.justify-between') : null;
  if (!trigger) return { ready: false, reason: 'no-provider-trigger', bodyLength };
  trigger.click();
  return { ready: true, bodyLength };
})()""".replace("__DIALOG__", _DIALOG_JS)

# Picks the provider that only the server's list carries, and returns every option the menu offered.
_PICK_MANIFEST_ONLY_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const options = Array.from(document.querySelectorAll('div.absolute.z-50 button'));
  const names = options.map((btn) => (btn.textContent || '').trim());
  const target = options.filter((btn) => /Volcengine Doubao|火山引擎 · 豆包搜索/.test(btn.textContent || ''));
  if (target.length !== 1 || target[0].disabled) {
    return { ready: false, reason: 'no-pickable-manifest-only-option', options: names, bodyLength };
  }
  target[0].click();
  return { ready: true, options: names, bodyLength };
})()"""

# The key field and the two actions of the picked provider; ``__TYPE__`` types a key the way a user would (the native
# setter plus an input event, which is what React listens to) and ``__READY__`` is the condition the probe waits for.
_KEY_FORM_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  __DIALOG__
  const key = dialog ? dialog.querySelector('input[type="password"]') : null;
  const validate = find(/^(Validate|验证)$/);
  const save = find(/^(Save|保存)$/);
  if (!key || !validate || !save) return { ready: false, reason: 'key-field-or-buttons-missing', bodyLength };
  __TYPE__
  return { ready: __READY__, keyTyped: key.value !== '', validateDisabled: validate.disabled, saveDisabled: save.disabled, bodyLength };
})()""".replace("__DIALOG__", _DIALOG_JS)
_KEY_FORM_SHOWN_JS = _KEY_FORM_JS.replace("__TYPE__", "").replace("__READY__", "true")
_TYPE_KEY_JS = _KEY_FORM_JS.replace(
    "__TYPE__",
    """Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(key, 'e2e-placeholder-key');
  key.dispatchEvent(new Event('input', { bubbles: true }));""",
).replace("__READY__", "true")
_ACTIONS_UNLOCKED_JS = _KEY_FORM_JS.replace("__TYPE__", "").replace(
    "__READY__", "key.value !== '' && !validate.disabled && !save.disabled"
)

# Picks Keenable from the same server-backed provider menu and returns every option offered.
_PICK_KEENABLE_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const options = Array.from(document.querySelectorAll('div.absolute.z-50 button'));
  const names = options.map((btn) => (btn.textContent || '').trim());
  const target = options.filter((btn) => /^Keenable$/.test((btn.textContent || '').trim()));
  if (target.length !== 1 || target[0].disabled) {
    return { ready: false, reason: 'no-pickable-keenable-option', options: names, bodyLength };
  }
  target[0].click();
  return { ready: true, options: names, bodyLength };
})()"""

_TYPE_KEY_JS_WITH_SECRET = _KEY_FORM_JS.replace(
    "__TYPE__",
    """Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(key, __KEY__);
  key.dispatchEvent(new Event('input', { bubbles: true }));""",
).replace("__READY__", "true")

_CLICK_SAVE_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  __DIALOG__
  const save = find(/^(Save|保存)$/);
  if (!save || save.disabled) return { ready: false, reason: 'save-locked', bodyLength };
  save.click();
  return { ready: true, bodyLength };
})()""".replace("__DIALOG__", _DIALOG_JS)

_KEENABLE_CARD_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const heading = Array.from(document.querySelectorAll('h3')).find(
    (el) => (el.textContent || '').trim() === 'Keenable',
  );
  const card = heading ? heading.closest('[class*="rounded-xl"][class*="border"]') : null;
  __DIALOG__
  return { ready: __READY__, hasCard: !!card, hasDialog: !!dialog, bodyLength };
})()""".replace("__DIALOG__", _DIALOG_JS)
_KEENABLE_SAVED_JS = _KEENABLE_CARD_JS.replace("__READY__", "!!card && !dialog")
_KEENABLE_RELOADED_JS = _KEENABLE_CARD_JS.replace("__READY__", "!!card && !dialog")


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


def _wait_stored_keenable(api_url: str, *, timeout_sec: float = 90.0) -> dict[str, object]:
    """Wait for the Keenable config to be stored, returning only non-secret fields."""
    deadline = time.monotonic() + timeout_sec
    while True:
        configs = fetch_config_value("searchServices", api_url=api_url).get("searchServiceConfigs")
        if isinstance(configs, list):
            for item in configs:
                if isinstance(item, dict) and item.get("search_service") == "keenable":
                    return {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "enabled": item.get("enabled"),
                        "priority": item.get("priority"),
                        "search_service": item.get("search_service"),
                    }
        assert time.monotonic() < deadline, "the server never stored the Keenable config"
        time.sleep(0.5)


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
    """The Add dialog reads the server's provider list, lets a provider only that list has be picked, and unlocks its actions."""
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
            _probe(client, page, _DIALOG_LOADED_JS)

            # D2: the menu lists a provider that only the server's list carries, and picking it works.
            _probe(client, page, _OPEN_MENU_JS)
            picked = _probe(client, page, _PICK_MANIFEST_ONLY_JS)
            options = picked.get("options")
            assert isinstance(options, list) and len(options) >= 5, json.dumps(picked, ensure_ascii=False)

            # D3: the picked provider needs a key, so both actions wait for it. (``_probe`` returns only once they are unlocked,
            # so a form that never unlocks surfaces as a timeout carrying the last state.)
            locked = _probe(client, page, _KEY_FORM_SHOWN_JS)
            detail = json.dumps(locked, ensure_ascii=False)
            assert locked.get("keyTyped") is False, detail
            assert locked.get("validateDisabled") is True and locked.get("saveDisabled") is True, detail
            _probe(client, page, _TYPE_KEY_JS)
            _probe(client, page, _ACTIONS_UNLOCKED_JS)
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
def test_search_dialog_saves_keenable_and_shows_its_name() -> None:
    """Keenable is in the server provider list, saves through the live verify route, and renders by its display name."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    backup = fetch_config_value("searchServices", api_url=api_url)
    api_key = resolve_test_env("KEENABLE_API_KEY")
    assert api_key, "KEENABLE_API_KEY must be set in .env.test"

    try:
        put_config_value("searchServices", _EMPTY_SETTING, api_url=api_url)
        warm_ui_route(_SEARCH_PATH)
        with open_settings_subroute(_SEARCH_PATH, timeout_ms=120_000) as (client, page):
            client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
            dismiss_blocking_modals(client, page)

            _probe(client, page, _CLICK_ADD_JS)
            _probe(client, page, _DIALOG_LOADED_JS)

            _probe(client, page, _OPEN_MENU_JS)
            picked = _probe(client, page, _PICK_KEENABLE_JS)
            options = picked.get("options")
            assert isinstance(options, list) and any("Keenable" in str(option) for option in options), picked

            locked = _probe(client, page, _KEY_FORM_SHOWN_JS)
            detail = json.dumps(locked, ensure_ascii=False)
            assert locked.get("keyTyped") is False, detail
            assert locked.get("validateDisabled") is True and locked.get("saveDisabled") is True, detail

            _probe(client, page, _TYPE_KEY_JS_WITH_SECRET.replace("__KEY__", json.dumps(api_key)))
            _probe(client, page, _ACTIONS_UNLOCKED_JS)
            _probe(client, page, _CLICK_SAVE_JS)
            saved = _probe(client, page, _KEENABLE_SAVED_JS, timeout_sec=120.0)
            assert saved.get("ready") is True, json.dumps(saved, ensure_ascii=False)

            stored = _wait_stored_keenable(api_url)
            assert stored.get("search_service") == "keenable", stored

            reload_mcp_page(client, page, target_url=f"{get_e2e_ui_url().rstrip('/')}{_SEARCH_PATH}", timeout_ms=90_000)
            dismiss_blocking_modals(client, page)
            reloaded = _probe(client, page, _KEENABLE_RELOADED_JS)
            assert reloaded.get("ready") is True, json.dumps(reloaded, ensure_ascii=False)
    finally:
        put_config_value("searchServices", backup or _EMPTY_SETTING, api_url=api_url)
