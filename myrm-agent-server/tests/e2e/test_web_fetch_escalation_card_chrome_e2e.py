"""Chrome E2E (Lane-B): the web_fetch remote-fallback settings card.

The live agent turn that reads a page through web_fetch_tool is ``test_web_fetch_live_turn_chrome_e2e.py``.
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

from cdp_chat.support import (  # noqa: E402
    fetch_config_value,
    get_e2e_api_url,
    put_config_value,
    wait_e2e_provider_ready,
)

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    open_settings_subroute,
    wait_for_state,
    warm_ui_route,
)

_EXPAND_AND_EXERCISE_CARD_JS = """(() => {
  const sections = Array.from(document.querySelectorAll('section'));
  const card = sections.find((el) =>
    /Remote Web Fetch Fallback|网页抓取远程兜底/i.test(el.textContent || '')
  );
  if (!card) return { ready: false, reason: 'card_missing', path: location.pathname };

  const headerBtn = card.querySelector('button[aria-expanded]');
  if (!headerBtn) return { ready: false, reason: 'expand_btn_missing' };
  if (headerBtn.getAttribute('aria-expanded') !== 'true') {
    headerBtn.click();
    return { ready: false, reason: 'expanding_card' };
  }

  const cardText = card.textContent || '';
  const leakedInternalTerms = /Turn 1 tools|prompt cache|Turn 1 工具装载|Prompt 缓存/i.test(cardText);

  const jinaInput = card.querySelector('input[type="password"]');
  const baseInput = card.querySelector('input[placeholder="https://api.firecrawl.dev"]');
  if (!jinaInput || !baseInput) {
    return { ready: false, reason: 'inputs_missing', cardText: cardText.slice(0, 400) };
  }

  const setInputValue = (el, val) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(el, val);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };

  if (!window.__wfE2eStep) {
    const passwordBefore = card.querySelectorAll('input[type="password"]').length;
    setInputValue(jinaInput, 'jina-e2e-live-key');
    setInputValue(baseInput, 'https://fc.e2e.example');
    window.__wfE2eStep = { passwordBefore };
    return { ready: false, reason: 'waiting_for_custom_base_render' };
  }

  const passwordInputs = Array.from(card.querySelectorAll('input[type="password"]'));
  if (passwordInputs.length < 2) {
    return { ready: false, reason: 'dedicated_key_input_not_revealed', count: passwordInputs.length };
  }

  const fcKeyInput = passwordInputs[1];
  if (fcKeyInput.value !== 'fc-e2e-dedicated-key') {
    setInputValue(fcKeyInput, 'fc-e2e-dedicated-key');
    return { ready: false, reason: 'setting_dedicated_fc_key' };
  }

  const switches = Array.from(card.querySelectorAll('button[role="switch"]'));
  const inheritSwitch = switches[1];
  const isolationCheckbox = card.querySelector('input[type="checkbox"]');
  return {
    ready: true,
    leakedInternalTerms,
    passwordBefore: window.__wfE2eStep.passwordBefore,
    passwordAfter: passwordInputs.length,
    inheritChecked: inheritSwitch ? inheritSwitch.getAttribute('aria-checked') : null,
    inheritDisabled: inheritSwitch ? Boolean(inheritSwitch.disabled) : null,
    isolationVisible: Boolean(isolationCheckbox),
  };
})()"""


def _wait_web_fetch_escalation_persisted(api_base: str, *, timeout_sec: float = 20.0) -> dict[str, object]:
    """Wait until debounced ConfigSyncManager writes all edited fields to the backend DB."""
    deadline = time.monotonic() + timeout_sec
    last_val: object = None
    while time.monotonic() < deadline:
        val = fetch_config_value("webFetchEscalation", api_url=api_base)
        last_val = val
        fc = val.get("firecrawl") if isinstance(val, dict) else None
        if (
            isinstance(val, dict)
            and val.get("jinaApiKey") == "jina-e2e-live-key"
            and isinstance(fc, dict)
            and fc.get("apiBase") == "https://fc.e2e.example"
            and fc.get("inheritFromSearch") is False
            and fc.get("api_key") == "fc-e2e-dedicated-key"
        ):
            return val
        time.sleep(0.5)
    raise AssertionError(f"webFetchEscalation did not persist expected fields within {timeout_sec}s; last={last_val!r}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_web_fetch_escalation_card_ui_and_persistence() -> None:
    """Lane-B: verify ToC copy hygiene, custom apiBase unlock, and concurrent debounced save to real DB."""
    api_base = get_e2e_api_url()
    if not wait_e2e_provider_ready(api_url=api_base):
        pytest.fail("E2E backend not ready for web_fetch escalation Chrome signoff")

    backup = fetch_config_value("webFetchEscalation", api_url=api_base)
    try:
        put_config_value(
            "webFetchEscalation",
            {
                "enabled": False,
                "jinaApiKey": None,
                "firecrawl": {
                    "inheritFromSearch": True,
                    "api_key": None,
                    "apiBase": None,
                    "networkIsolationConfirmed": False,
                },
                "sessionCap": 5,
            },
            api_url=api_base,
        )
        warm_ui_route("/settings/search")
        with open_settings_subroute("/settings/search", timeout_ms=90_000) as (client, page):
            dismiss_blocking_modals(client, page)
            result = wait_for_state(
                client,
                page,
                _EXPAND_AND_EXERCISE_CARD_JS,
                timeout_sec=_warm_ui_parallel_wait_sec(120.0),
            )
            assert result.get("ready") is True, json.dumps(result, ensure_ascii=False)
            assert result.get("leakedInternalTerms") is False, result
            assert result.get("passwordBefore") == 1, result
            assert result.get("passwordAfter") == 2, result
            assert result.get("inheritChecked") == "false", result
            assert result.get("inheritDisabled") is True, result
            assert result.get("isolationVisible") is True, result

            persisted = _wait_web_fetch_escalation_persisted(api_base, timeout_sec=20.0)
            print(f"E2E_WEB_FETCH_ESCALATION_PERSISTED: {json.dumps(persisted)}", flush=True)
    finally:
        if backup:
            put_config_value("webFetchEscalation", backup, api_url=api_base)


_TRIGGER_CUSTOM_BASE_VERIFY_JS = """(() => {
  const sections = Array.from(document.querySelectorAll('section'));
  const card = sections.find((el) =>
    /Remote Web Fetch Fallback|网页抓取远程兜底/i.test(el.textContent || '')
  );
  if (!card) return { ready: false, reason: 'card_missing' };

  const headerBtn = card.querySelector('button[aria-expanded]');
  if (!headerBtn) return { ready: false, reason: 'expand_btn_missing' };
  if (headerBtn.getAttribute('aria-expanded') !== 'true') {
    headerBtn.click();
    return { ready: false, reason: 'expanding_card' };
  }

  const baseInput = card.querySelector('input[placeholder="https://api.firecrawl.dev"]');
  if (!baseInput) return { ready: false, reason: 'base_input_missing' };

  const setInputValue = (el, val) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(el, val);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };

  if (baseInput.value !== 'http://127.0.0.1:3002') {
    setInputValue(baseInput, 'http://127.0.0.1:3002');
    return { ready: false, reason: 'setting_http_loopback_base' };
  }

  const pwInputs = Array.from(card.querySelectorAll('input[type="password"]'));
  if (pwInputs.length < 2) return { ready: false, reason: 'waiting_for_dedicated_key_input' };
  if (pwInputs[1].value !== 'fc-e2e-verify-key') {
    setInputValue(pwInputs[1], 'fc-e2e-verify-key');
    return { ready: false, reason: 'setting_verify_key' };
  }

  if (!window.__wfVerifyClicked) {
    const verifyBtn = Array.from(card.querySelectorAll('button')).find((el) =>
      /Test Firecrawl|测试 Firecrawl/i.test(el.textContent || '')
    );
    if (!verifyBtn || verifyBtn.disabled) return { ready: false, reason: 'verify_btn_not_ready' };
    window.__wfVerifyClicked = true;
    verifyBtn.click();
    return { ready: false, reason: 'waiting_for_verify_toast' };
  }

  const toasts = Array.from(document.querySelectorAll('[data-sonner-toast]')).map((el) =>
    (el.textContent || '').trim()
  );
  const failedToast = toasts.find((t) =>
    /Remote fetch verification failed|远程抓取验证失败/i.test(t)
  );
  if (!failedToast) return { ready: false, reason: 'waiting_for_failed_toast', toasts };
  return { ready: true, toast: failedToast, allToasts: toasts };
})()"""


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_web_fetch_escalation_verify_custom_base_rejection_toast() -> None:
    """Lane-B failure path: clicking Test Firecrawl on unconfirmed loopback apiBase hits real endpoint_policy."""
    api_base = get_e2e_api_url()
    if not wait_e2e_provider_ready(api_url=api_base):
        pytest.fail("E2E backend not ready for Firecrawl verify rejection Chrome signoff")

    backup = fetch_config_value("webFetchEscalation", api_url=api_base)
    try:
        put_config_value(
            "webFetchEscalation",
            {
                "enabled": False,
                "jinaApiKey": None,
                "firecrawl": {
                    "inheritFromSearch": True,
                    "api_key": None,
                    "apiBase": None,
                    "networkIsolationConfirmed": False,
                },
                "sessionCap": 5,
            },
            api_url=api_base,
        )
        warm_ui_route("/settings/search")
        with open_settings_subroute("/settings/search", timeout_ms=90_000) as (client, page):
            dismiss_blocking_modals(client, page)
            result = wait_for_state(
                client,
                page,
                _TRIGGER_CUSTOM_BASE_VERIFY_JS,
                timeout_sec=_warm_ui_parallel_wait_sec(120.0),
            )
            assert result.get("ready") is True, json.dumps(result, ensure_ascii=False)
            toast_text = str(result.get("toast") or "")
            print(f"E2E_FIRECRAWL_VERIFY_TOAST: {toast_text}", flush=True)
            assert "inherit" not in toast_text.lower(), f"unexpected inherit deadlock error: {toast_text!r}"
            assert any(tok in toast_text.lower() for tok in ("isolat", "confirm", "https", "network", "隔离", "确认")), (
                f"expected endpoint_policy isolation/https rejection message, got: {toast_text!r}"
            )
    finally:
        if backup:
            put_config_value("webFetchEscalation", backup, api_url=api_base)
