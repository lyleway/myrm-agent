"""Chrome E2E: the ``/context`` slash command opens the context usage panel, and says why when there is none to open.

The panel belongs to the usage ring of the composer, which shows only once a reply has used context and only while the
"show context usage" setting is on. Picking ``/context`` (or one of its aliases, ``/ctx`` and ``/footprint``) from the slash
palette asks that ring to open its panel, so the user need not find the ring; with no ring on screen the command shows a toast
instead of doing nothing. Every node picks the command in the real palette of a real chat page and reads the result off the
page: the panel the ring owns, and the toast copy the page ships in its own locale files.

- A chat with replies: each of the three names opens the panel.
- A chat without a reply has no ring: the toast, and no panel.
- The setting switched off on the real preferences page hides the ring of a chat with replies: the same toast.
- A real model's first reply brings the ring, and the panel the command opens shows the usage the server measured for it.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_context_command_chrome_e2e.py
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    composer,
    dismiss_blocking_modals,
    ensure_desktop_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_mcp_page,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_e2e_provider_ready,
    wait_for_state,
    warm_ui_route,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402

_LOCALES_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "locales"

_LIVE_PROMPT = "Reply with exactly one word: hello."
_SETTING_SYNC_TIMEOUT_SEC = 30.0
# What the chat page gets to bind to its chat on an idle host; ``_warm_ui_parallel_wait_sec`` stretches it with the Chrome E2E
# peers that contend for the shared UI.
_CHAT_PAGE_WAIT_BASE_SEC = 90.0
_CHAT_PAGE_REQUEST_FLOOR_SEC = 300.0

_BRIDGE_READY_JS = """(() => ({
  ready: !!window.__MYRM_E2E_CHAT__?.attachToChat && !!document.querySelector('[data-chat-input]'),
}))()"""

_ATTACH_CHAT_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.attachToChat) return { ok: false, err: 'no-bridge' };
  await bridge.attachToChat(__MYRM_CHAT_ID__);
  const store = window.__myrmChatStore?.getState?.();
  return {
    ok: Boolean(document.querySelector('[data-chat-input]')) && Boolean(store?.isMessagesLoaded) && !store?.notFound,
    isMessagesLoaded: Boolean(store?.isMessagesLoaded),
    notFound: Boolean(store?.notFound),
  };
})()"""

# The page's own route binds it to its chat; this is that binding read off the store.
_CHAT_BOUND_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  return {
    ready:
      store?.chatId === __MYRM_CHAT_ID__ &&
      Boolean(store?.isMessagesLoaded) &&
      !store?.loading &&
      !store?.notFound &&
      !store?.loadError &&
      Boolean(document.querySelector('[data-chat-input]')),
  };
})()"""

# What the open panel shows, next to the usage the last reply carried; the total is formatted the way the panel formats it.
_PANEL_USAGE_JS = """(() => {
  const panel = document.querySelector('[data-testid="context-usage-panel"]');
  const breakdown = document.querySelector('[data-testid="context-budget-breakdown"]');
  const store = window.__myrmChatStore?.getState?.();
  const messages = Array.isArray(store?.messages) ? store.messages : [];
  const budgeted = messages.filter((m) => m?.role === 'assistant' && m?.contextBudget);
  const budget = budgeted.length ? budgeted[budgeted.length - 1].contextBudget : null;
  const tokens = Number(budget?.current_tokens ?? 0);
  const total = tokens >= 1000000 ? `${(tokens / 1000000).toFixed(1)}M` : tokens >= 1000 ? `${(tokens / 1000).toFixed(1)}K` : String(tokens);
  return {
    ready: Boolean(panel) && Boolean(breakdown) && Boolean(budget),
    currentTokens: tokens,
    turnCount: budget?.turn_count ?? null,
    expectedTotal: total,
    breakdownText: String(breakdown?.textContent ?? ''),
  };
})()"""

_PRESS_SWITCH_JS = """(() => {
  const el = document.querySelector('[data-testid="config-showContextUsage"]');
  if (!el) return { ok: false, err: 'switch-not-found' };
  el.click();
  return { ok: true };
})()"""


def _usage_js(ready: str) -> str:
    """Whether the usage ring and its panel are on screen; ``ready`` is the JavaScript condition the wait settles on."""
    return f"""(() => {{
  const hasRing = Boolean(document.querySelector('[data-testid="context-usage-indicator"]'));
  const panelOpen = Boolean(document.querySelector('[data-testid="context-usage-panel"]'));
  return {{ ready: {ready}, hasRing, panelOpen }};
}})()"""


def _switch_js(*, on: bool) -> str:
    """The 'show context usage' switch of the preferences page; ready once it reads ``on``."""
    return f"""(() => {{
  const el = document.querySelector('[data-testid="config-showContextUsage"]');
  const checked = el?.getAttribute('aria-checked') === 'true';
  return {{ ready: Boolean(el) && checked === {json.dumps(on)}, found: Boolean(el), checked }};
}})()"""


def _unavailable_copies() -> tuple[str, ...]:
    """The toast the command shows with no panel to open, in every language the page ships."""
    copies: list[str] = []
    for locale in ("en", "zh"):
        document = json.loads((_LOCALES_DIR / f"{locale}.json").read_text(encoding="utf-8"))
        copies.append(str(document["commands"]["builtin"]["contextUnavailable"]))
    return tuple(copies)


def _seed(api_url: str, route: str, id_prefix: str) -> tuple[str, str]:
    """Seed a chat through one of the E2E seed routes; returns the chat id and the route of its page."""
    seeded = http_json("POST", f"{api_url}/api/v1/chats/test/{route}")
    assert isinstance(seeded, dict), seeded
    chat_id = str(seeded.get("chat_id") or "")
    assert chat_id.startswith(id_prefix), seeded
    return chat_id, str(seeded.get("ui_path") or f"/{chat_id}")


def _stored_ring_setting(api_url: str) -> bool:
    """What the server holds for 'show context usage': on, until the user saves otherwise."""
    stored = http_json("GET", f"{api_url}/api/v1/config/personalSettings")
    value = stored.get("value") if isinstance(stored, dict) else None
    assert isinstance(value, dict), stored
    return value.get("showContextUsage", True) is True


def _wait_for_stored_ring_setting(api_url: str, *, on: bool) -> None:
    deadline = time.monotonic() + _SETTING_SYNC_TIMEOUT_SEC
    while _stored_ring_setting(api_url) is not on:
        assert time.monotonic() < deadline, f"the server did not keep showContextUsage={on} within {_SETTING_SYNC_TIMEOUT_SEC}s"
        time.sleep(0.5)


def _set_usage_ring_setting(api_url: str, *, on: bool) -> None:
    """Switch 'show context usage' on the real preferences page and keep the page open until the server holds the choice.

    The page loads its settings from the server after it opens, so the switch is pressed only once it shows what the server
    holds. It writes the choice back a moment after the press, so a page closed right away would lose it; the chat page
    opened afterwards reads the choice from the server as well, so it has to have landed there first.
    """
    held = _stored_ring_setting(api_url)
    if held is on:
        return
    warm_ui_route("/settings/preferences")
    with open_settings_subroute("/settings/preferences", timeout_ms=120_000) as (client, page):
        dismiss_blocking_modals(client, page)
        loaded = wait_for_state(client, page, _switch_js(on=held), timeout_sec=90.0)
        assert loaded.get("ready") is True, loaded
        pressed = client.evaluate(page, _PRESS_SWITCH_JS, timeout_sec=15.0)
        assert isinstance(pressed, dict) and pressed.get("ok") is True, pressed
        settled = wait_for_state(client, page, _switch_js(on=on), timeout_sec=30.0)
        assert settled.get("ready") is True, settled
        _wait_for_stored_ring_setting(api_url, on=on)


@contextmanager
def _open_chat_page(chat_id: str, chat_path: str, *, will_send: bool = False) -> Iterator[tuple[ChromeMcpClient, McpPage]]:
    """A desktop-sized page of the seeded chat, bound to it and ready for the composer.

    The page's route binds it to the chat. A node that sends a turn also has the chat bridge attach it, and the bridge
    first waits for the providers a send needs; a node that only opens the usage panel never sends, so it reads the
    binding off the store and does not wait for providers the runtime may not hold.
    """
    wait_sec = _warm_ui_parallel_wait_sec(_CHAT_PAGE_WAIT_BASE_SEC)
    warm_ui_route(chat_path)
    # The request ceiling must not undercut the stretched wait, or the evaluate below would give up at the ceiling.
    with open_mcp_page(
        f"{get_e2e_ui_url().rstrip('/')}{chat_path}", request_timeout_sec=max(_CHAT_PAGE_REQUEST_FLOOR_SEC, wait_sec)
    ) as (client, page):
        ensure_desktop_viewport(client, page)
        dismiss_blocking_modals(client, page)
        chat_id_json = json.dumps(chat_id)
        if will_send:
            bridge = wait_for_state(client, page, _BRIDGE_READY_JS, timeout_sec=wait_sec)
            assert bridge.get("ready") is True, bridge
            attached = client.evaluate(page, _ATTACH_CHAT_JS.replace("__MYRM_CHAT_ID__", chat_id_json), timeout_sec=wait_sec)
            assert isinstance(attached, dict) and attached.get("ok") is True, attached
        else:
            bound = wait_for_state(client, page, _CHAT_BOUND_JS.replace("__MYRM_CHAT_ID__", chat_id_json), timeout_sec=wait_sec)
            assert bound.get("ready") is True, bound
        yield client, page


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("typed", [None, "ctx", "footprint"], ids=["context", "ctx", "footprint"])
def test_context_command_opens_the_usage_panel_of_a_chat_with_replies(typed: str | None) -> None:
    """With a usage ring on screen, ``/context`` and its aliases open its panel without a click on the ring."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, chat_path = _seed(api_url, "seed-context-retention-fixture", "e2econtextret")

    with _open_chat_page(chat_id, chat_path) as (client, page):
        before = wait_for_state(client, page, _usage_js("hasRing"), timeout_sec=90.0)
        assert before.get("ready") is True, f"the chat shows no usage ring: {before}"
        assert before.get("panelOpen") is False, f"the panel must start closed: {before}"

        composer.pick_slash_command(client, page, "context", typed=typed)

        after = wait_for_state(client, page, _usage_js("panelOpen"), timeout_sec=30.0)
        assert after.get("ready") is True, f"/{typed or 'context'} did not open the usage panel: {after}"


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_context_command_explains_itself_when_no_usage_ring_is_on_screen() -> None:
    """A chat that has no reply yet has no ring: ``/context`` toasts why instead of staying silent."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, chat_path = _seed(api_url, "seed-skill-chip-composer-fixture", "e2eslashchip")

    with _open_chat_page(chat_id, chat_path) as (client, page):
        before = wait_for_state(client, page, _usage_js("true"), timeout_sec=60.0)
        assert before.get("hasRing") is False, f"a chat without replies must have no usage ring: {before}"
        composer.watch_toasts(client, page)

        composer.pick_slash_command(client, page, "context")

        composer.wait_for_toast(client, page, *_unavailable_copies(), timeout_sec=30.0)
        after = wait_for_state(client, page, _usage_js("true"), timeout_sec=15.0)
        assert after.get("panelOpen") is False, f"there is no panel to open: {after}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_context_command_explains_itself_when_the_setting_hides_the_usage_ring() -> None:
    """A chat with replies shows no ring once the user switches the setting off: ``/context`` toasts why instead of staying silent."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, chat_path = _seed(api_url, "seed-context-retention-fixture", "e2econtextret")

    _set_usage_ring_setting(api_url, on=False)
    try:
        with _open_chat_page(chat_id, chat_path) as (client, page):
            before = wait_for_state(client, page, _usage_js("true"), timeout_sec=60.0)
            assert before.get("hasRing") is False, f"the switched-off setting must hide the usage ring: {before}"
            composer.watch_toasts(client, page)

            composer.pick_slash_command(client, page, "context")

            composer.wait_for_toast(client, page, *_unavailable_copies(), timeout_sec=30.0)
            after = wait_for_state(client, page, _usage_js("true"), timeout_sec=15.0)
            assert after.get("panelOpen") is False, f"there is no panel to open: {after}"
    finally:
        _set_usage_ring_setting(api_url, on=True)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_context_command_opens_the_panel_with_the_usage_of_a_real_turn() -> None:
    """Before a reply there is no ring; after a real one the ring is there and ``/ctx`` opens a panel with that turn's usage."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"
    chat_id, chat_path = _seed(api_url, "seed-skill-chip-composer-fixture", "e2eslashchip")

    with _open_chat_page(chat_id, chat_path, will_send=True) as (client, page):
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        before = wait_for_state(client, page, _usage_js("true"), timeout_sec=60.0)
        assert before.get("hasRing") is False, f"a chat without replies must have no usage ring: {before}"

        composer.send_live_message(client, page, _LIVE_PROMPT)
        answered = composer.wait_for_live_reply(client, page, timeout_sec=240.0)
        shown = wait_for_state(client, page, _usage_js("hasRing"), timeout_sec=60.0)
        assert shown.get("ready") is True and shown.get("panelOpen") is False, f"the reply brought no closed usage ring: {shown}"

        composer.pick_slash_command(client, page, "context", typed="ctx")

        panel = wait_for_state(client, page, _PANEL_USAGE_JS, timeout_sec=30.0)

    print(f"E2E_CONTEXT_COMMAND_LIVE: reply={answered['reply']!r} panel={panel}", flush=True)
    tokens, expected_total = panel["currentTokens"], panel["expectedTotal"]
    assert isinstance(tokens, int | float) and tokens > 0, f"the reply carries no measured usage: {panel}"
    assert isinstance(expected_total, str) and expected_total in str(panel["breakdownText"]), (
        f"the panel does not show the usage of the reply: {panel}"
    )
    assert isinstance(panel["turnCount"], int) and panel["turnCount"] >= 1, f"the panel has no server turn count: {panel}"
