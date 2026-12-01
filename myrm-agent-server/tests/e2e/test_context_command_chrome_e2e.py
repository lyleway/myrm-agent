"""Chrome E2E: the ``/context`` slash command opens the context usage panel, and says why when there is none to open.

The panel belongs to the usage ring of the composer, which shows only once a reply has used context. Picking ``/context`` from
the slash palette asks that ring to open its panel, so the user need not find the ring; with no ring on screen the command
shows a toast instead of doing nothing. Both nodes pick the command in the real palette of a real chat page and read the
result off the page: the panel the ring owns, and the toast copy the page ships in its own locale files.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_context_command_chrome_e2e.py
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    composer,
    dismiss_blocking_modals,
    ensure_desktop_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)

_LOCALES_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "locales"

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


def _usage_js(ready: str) -> str:
    """Whether the usage ring and its panel are on screen; ``ready`` is the JavaScript condition the wait settles on."""
    return f"""(() => {{
  const hasRing = Boolean(document.querySelector('[data-testid="context-usage-indicator"]'));
  const panelOpen = Boolean(document.querySelector('[data-testid="context-usage-panel"]'));
  return {{ ready: {ready}, hasRing, panelOpen }};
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


@contextmanager
def _open_chat_page(chat_id: str, chat_path: str) -> Iterator[tuple[ChromeMcpClient, McpPage]]:
    """A desktop-sized page of the seeded chat, attached to it and ready for the composer."""
    warm_ui_route(chat_path)
    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}{chat_path}", request_timeout_sec=300.0) as (client, page):
        ensure_desktop_viewport(client, page)
        dismiss_blocking_modals(client, page)
        bridge = wait_for_state(client, page, _BRIDGE_READY_JS, timeout_sec=90.0)
        assert bridge.get("ready") is True, bridge
        attached = client.evaluate(page, _ATTACH_CHAT_JS.replace("__MYRM_CHAT_ID__", json.dumps(chat_id)), timeout_sec=60.0)
        assert isinstance(attached, dict) and attached.get("ok") is True, attached
        yield client, page


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_context_command_opens_the_usage_panel_of_a_chat_with_replies() -> None:
    """With a usage ring on screen, ``/context`` opens its panel without a click on the ring."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, chat_path = _seed(api_url, "seed-context-retention-fixture", "e2econtextret")

    with _open_chat_page(chat_id, chat_path) as (client, page):
        before = wait_for_state(client, page, _usage_js("hasRing"), timeout_sec=90.0)
        assert before.get("ready") is True, f"the chat shows no usage ring: {before}"
        assert before.get("panelOpen") is False, f"the panel must start closed: {before}"

        composer.pick_slash_command(client, page, "context")

        after = wait_for_state(client, page, _usage_js("panelOpen"), timeout_sec=30.0)
        assert after.get("ready") is True, f"/context did not open the usage panel: {after}"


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
