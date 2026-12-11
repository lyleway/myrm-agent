"""Chrome READ E2E: Settings > System shows the privacy-curtain re-lock failure, and clears it when the shell recovers.

The curtain card talks to the desktop shell over Tauri IPC, so a plain Chrome never mounts it. This test fakes only that
IPC boundary: a page-local shim answers ``privacy_curtain_status`` and ``screen_lock_platform_support`` and carries the
``curtain:state-changed`` event, injected before the document loads through a DevTools session of its own. Everything on
the web side is real: the Next dev server, the card component, the settings route and the shipped locale files. The shell
side (a real re-lock against a real lock screen) needs a desktop session and is covered by the shell's own tests.

Assertions: with a re-lock failure on record the card renders one ``role="alert"`` row that carries the localized title and
the shell's error text; once the shell clears the failure and announces the change, the card re-reads the status and the row
goes away.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import (  # pyright: ignore[reportMissingImports]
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
from tests.support.chrome_mcp_e2e.devtools_session import page_devtools_session  # pyright: ignore[reportMissingImports]

_FRONTEND_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend"
_LOCALES = ("en", "zh")
_RELOCK_FAILURE = "LockWorkStation failed (error 5)"

_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""

# Stands in for the Tauri runtime in the page. ``useTauri`` only checks that ``__TAURI_INTERNALS__`` exists, and the
# ``@tauri-apps/api`` calls reach the shell through ``invoke`` and ``transformCallback``; ``listen`` registers through
# the ``plugin:event|listen`` command. ``window.__TAURI__`` stays unset, so the rest of the app keeps its web behavior.
_SHELL_SHIM_TEMPLATE = """(() => {
  if ('__TAURI_INTERNALS__' in window) return;
  let nextId = 1;
  const callbacks = new Map();
  const listeners = [];
  const shell = {
    status: { active: true, relockError: __RELOCK_FAILURE__ },
    statusReadsSinceClear: 0,
    cleared: false,
    clearFailure() {
      shell.status = { active: false, relockError: null };
      shell.cleared = true;
      for (const listener of listeners.filter((entry) => entry.event === 'curtain:state-changed')) {
        const callback = callbacks.get(listener.handlerId);
        if (callback) callback({ event: listener.event, id: listener.eventId, payload: null });
      }
    },
  };
  window.__MYRM_E2E_SHELL__ = shell;
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = {
    unregisterListener(event, eventId) {
      const index = listeners.findIndex((entry) => entry.event === event && entry.eventId === eventId);
      if (index >= 0) listeners.splice(index, 1);
    },
  };
  window.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: 'main' }, currentWebview: { windowLabel: 'main', label: 'main' } },
    transformCallback(callback) {
      const id = nextId++;
      callbacks.set(id, callback);
      return id;
    },
    unregisterCallback(id) {
      callbacks.delete(id);
    },
    convertFileSrc: (path) => path,
    async invoke(command, args) {
      switch (command) {
        case 'privacy_curtain_status':
          if (shell.cleared) shell.statusReadsSinceClear += 1;
          return { ...shell.status };
        case 'screen_lock_platform_support':
          return {
            curtain_supported: true,
            curtain_capture_excluded_on_desktop: true,
            curtain_capture_exclusion_ready: true,
            platform: 'windows',
          };
        case 'plugin:event|listen': {
          const eventId = nextId++;
          listeners.push({ event: args.event, eventId, handlerId: args.handler });
          return eventId;
        }
        default:
          return null;
      }
    },
  };
})()"""

_CLEAR_FAILURE_JS = """(() => {
  window.__MYRM_E2E_SHELL__.clearFailure();
  return true;
})()"""


def _locale_values(*path: str) -> list[str]:
    """The string at ``settings.<path>`` in every shipped locale."""
    values: list[str] = []
    for locale in _LOCALES:
        node = json.loads((_FRONTEND_DIR / "locales" / f"{locale}.json").read_text(encoding="utf-8"))["settings"]
        for part in path:
            node = node[part]
        values.append(str(node))
    return values


def _card_anchor_id() -> str:
    """The section id the card carries, read from the frontend constant so a rename cannot leave this test stale."""
    source = (_FRONTEND_DIR / "src/lib/desktop/desktopSettingsAnchors.ts").read_text(encoding="utf-8")
    match = re.search(r"MYRM_PRIVACY_CURTAIN_SETTINGS_ANCHOR\s*=\s*'([^']+)'", source)
    assert match is not None, "MYRM_PRIVACY_CURTAIN_SETTINGS_ANCHOR is no longer declared in desktopSettingsAnchors.ts"
    return match.group(1)


def _card_state_js(*, failure_row: bool) -> str:
    """Whether the card is mounted and its failure row is (or is no longer) shown, plus what the row says.

    The cleared state also needs the card to have re-read the status after the shell announced the change, so a
    card that merely had not read the status yet cannot pass for a cleared one.
    """
    reread_after_clear = "true" if failure_row else "window.__MYRM_E2E_SHELL__.statusReadsSinceClear >= 1"
    return f"""(() => {{
  const card = document.getElementById({json.dumps(_card_anchor_id())});
  const row = card ? card.querySelector('[role="alert"]') : null;
  const shell = window.__MYRM_E2E_SHELL__;
  return {{
    ready:
      !!document.querySelector('[data-testid="settings-layout"]') &&
      card !== null &&
      (row !== null) === {str(failure_row).lower()} &&
      {reread_after_clear},
    cardShown: card !== null,
    rowText: row ? row.textContent : null,
    shellInstalled: !!shell,
    statusReadsSinceClear: shell ? shell.statusReadsSinceClear : null,
    pathname: location.pathname,
  }};
}})()"""


@pytest.mark.chrome_e2e(
    execution_mode="SHARED",
    access_scope="READ",
    workload="STANDARD",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_chrome_ui_privacy_curtain_card_shows_and_clears_relock_failure() -> None:
    """A recorded re-lock failure is visible on the card; a recovered shell clears it without a reload."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url().rstrip("/")
    system_url = f"{ui_url}/settings/system"
    prepare_e2e_ui_session(api_url)

    warm_ui_route("/settings")
    warm_ui_route("/settings/system", timeout_sec=_warm_ui_parallel_wait_sec(180.0))
    with open_settings_subroute("/settings/system", timeout_ms=120_000) as (client, page):
        client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
        dismiss_blocking_modals(client, page)

        shim = _SHELL_SHIM_TEMPLATE.replace("__RELOCK_FAILURE__", json.dumps(_RELOCK_FAILURE))
        # The shim must exist before the page's own scripts run, so it is registered for new documents and the page is
        # reloaded; the registration lasts as long as this session, which stays open for the whole check. The browser
        # only runs a session's new-document scripts while that session has the Page domain enabled.
        with page_devtools_session(page) as session:
            session.call("Page.enable", {})
            session.call("Page.addScriptToEvaluateOnNewDocument", {"source": shim})
            reload_mcp_page(client, page, timeout_ms=120_000)

            shown = wait_for_state(
                client,
                page,
                _card_state_js(failure_row=True),
                timeout_sec=_warm_ui_parallel_wait_sec(180.0),
                page_url=system_url,
            )
            assert shown.get("ready") is True, json.dumps(shown, indent=2, ensure_ascii=False)
            row_text = str(shown.get("rowText"))
            titles = _locale_values("privacyCurtain", "relockFailedTitle")
            assert any(title in row_text for title in titles), f"failure row lacks the localized title {titles}: {row_text!r}"
            assert _RELOCK_FAILURE in row_text, f"failure row lacks the shell's error text: {row_text!r}"

            assert client.evaluate(page, _CLEAR_FAILURE_JS) is True
            cleared = wait_for_state(
                client,
                page,
                _card_state_js(failure_row=False),
                timeout_sec=_warm_ui_parallel_wait_sec(60.0),
                page_url=system_url,
            )
            assert cleared.get("ready") is True, json.dumps(cleared, indent=2, ensure_ascii=False)
            assert cleared.get("rowText") is None, json.dumps(cleared, indent=2, ensure_ascii=False)
