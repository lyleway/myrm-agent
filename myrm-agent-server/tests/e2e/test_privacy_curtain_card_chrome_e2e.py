"""Chrome READ E2E: the privacy-curtain card on Settings > System when the desktop shell refuses to re-lock.

The card talks to the desktop shell over Tauri IPC, so a plain Chrome never mounts it. These nodes fake only that IPC
boundary: a page-local shim answers ``privacy_curtain_status``, ``hide_privacy_curtain`` and ``screen_lock_platform_support``
and carries the ``curtain:state-changed`` event, injected before the document loads through a DevTools session of its own.
Everything on the web side is real: the Next dev server, the card component, the settings route, the shipped locale files and
the browser's layout. The shell side (a real re-lock against a real lock screen) needs a desktop session and is covered by the
shell's own tests.

One scenario per node:

- lifecycle (en and zh): a failure on record when the page opens shows one ``role="alert"`` row with that language's title and
  the shell's error text; once the shell announces recovery the card re-reads the status and the row goes away.
- plain text: a failure announced while the card is open is shown as text, whatever the shell's error output contains.
- phone screens (390 px and the 320 px reflow width): the row stays inside the card and the screen, wraps a long unbroken
  token, and adds no sideways scroll to the page.
- release: the card's own release button clears the row and asks the shell to hide the curtain once.
"""

# The step gate's pyright cannot see the server's namespace package ``tests`` (the harness' regular ``tests`` package
# shadows it), so ``tests.support`` imports are reported as unresolved although pytest imports them fine.
# pyright: reportMissingImports=false

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import (
    SCREENS,
    ChromeMcpClient,
    McpPage,
    Viewport,
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    emulated_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_settings_subroute,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_mcp_e2e.devtools_session import page_devtools_session
from tests.support.context_compaction_e2e import locale_text, read_locale_cookie, set_locale_cookie

_FRONTEND_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend"
_LOCALES = ("en", "zh")
_PHONE_SCREENS = [(name, viewport) for name, viewport in SCREENS if viewport is not None]
_LAYOUT_READINGS = ("viewportWidth", "rowLeft", "rowRight", "rowOverflowPx", "clipperRight", "documentScrollWidth")

_HEALTHY = {"active": True, "relockError": None}
# What the shell records for a refused Windows lock request: the Display of ``ScreenLockError``.
_RELOCK_FAILURE = "screen lock operation failed: LockWorkStation was refused (Win32 error 5)"
# ``loginctl`` stderr can carry markup, quotes and braces; the card has to show them as the text they are.
_MARKUP_FAILURE = (
    "screen lock operation failed: loginctl lock-session exited with code 1: "
    '<img src=x onerror="window.__MYRM_E2E_INJECTED__=1"><b>Access denied</b> & "quoted" {name}'
)
# A D-Bus error can carry a long token with no break opportunity; a phone has to wrap it instead of scrolling sideways.
_LONG_TOKEN_FAILURE = (
    "screen lock operation failed: loginctl lock-session exited with code 1: Failed to activate "
    "/org/freedesktop/login1/session/_3/org.freedesktop.login1.Session.Lock.Failed.Because.The.Session.Bus.Peer.Went.Away"
)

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
    status: __INITIAL_STATUS__,
    readsSinceAnnounce: 0,
    hideCalls: 0,
    announce(status) {
      shell.status = status;
      shell.readsSinceAnnounce = 0;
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
          shell.readsSinceAnnounce += 1;
          return { ...shell.status };
        case 'hide_privacy_curtain':
          shell.hideCalls += 1;
          shell.status = { active: false, relockError: null };
          return null;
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


def _shell_shim(status: dict[str, object]) -> str:
    """The shim whose first ``privacy_curtain_status`` answer is ``status``."""
    return _SHELL_SHIM_TEMPLATE.replace("__INITIAL_STATUS__", json.dumps(status))


def _announce_js(status: dict[str, object]) -> str:
    """The shell records ``status`` and broadcasts ``curtain:state-changed``."""
    return f"(() => {{ window.__MYRM_E2E_SHELL__.announce({json.dumps(status)}); return true; }})()"


def _any_locale(*path: str) -> list[str]:
    """The string at ``settings.<path>`` in every shipped locale."""
    return [locale_text(locale, "settings", *path) for locale in _LOCALES]


def _card_anchor_id() -> str:
    """The section id the card carries, read from the frontend constant so a rename cannot leave this test stale."""
    source = (_FRONTEND_DIR / "src/lib/desktop/desktopSettingsAnchors.ts").read_text(encoding="utf-8")
    match = re.search(r"MYRM_PRIVACY_CURTAIN_SETTINGS_ANCHOR\s*=\s*'([^']+)'", source)
    assert match is not None, "MYRM_PRIVACY_CURTAIN_SETTINGS_ANCHOR is no longer declared in desktopSettingsAnchors.ts"
    return match.group(1)


def _card_state_js(*, failure_row: bool, reread: bool = False) -> str:
    """Whether the card is mounted and its failure row is (or is no longer) shown, plus what the row says and where it is.

    ``reread`` also requires the card to have read the status again since the shell last announced a change, so a card
    that merely had not read the status yet cannot pass for one that took the change in.
    """
    return f"""(() => {{
  const card = document.getElementById({json.dumps(_card_anchor_id())});
  const row = card ? card.querySelector('[role="alert"]') : null;
  const [title, message] = row ? row.querySelectorAll('p') : [];
  const shell = window.__MYRM_E2E_SHELL__;
  const box = row ? row.getBoundingClientRect() : null;
  let clipper = row ? row.parentElement : null;
  while (clipper && getComputedStyle(clipper).overflowX !== 'hidden') clipper = clipper.parentElement;
  const clip = clipper ? clipper.getBoundingClientRect() : null;
  return {{
    ready:
      !!document.querySelector('[data-testid="settings-layout"]') &&
      card !== null &&
      (row !== null) === {str(failure_row).lower()} &&
      (!{str(reread).lower()} || (!!shell && shell.readsSinceAnnounce >= 1)),
    cardHeading: card && card.querySelector('h2') ? card.querySelector('h2').textContent : null,
    rowTitle: title ? title.textContent : null,
    rowMessage: message ? message.textContent : null,
    rowMessageElements: message ? message.children.length : null,
    injected: window.__MYRM_E2E_INJECTED__ === 1,
    rowLeft: box ? box.left : null,
    rowRight: box ? box.right : null,
    rowOverflowPx: row ? row.scrollWidth - row.clientWidth : null,
    clipperRight: clip ? clip.right : null,
    viewportWidth: window.innerWidth,
    documentScrollWidth: document.documentElement.scrollWidth,
    hideCalls: shell ? shell.hideCalls : null,
    shellInstalled: !!shell,
    pathname: location.pathname,
  }};
}})()"""


def _click_release_js() -> str:
    labels = json.dumps(_any_locale("privacyCurtain", "release"))
    return f"""(() => {{
  const card = document.getElementById({json.dumps(_card_anchor_id())});
  const button = card ? [...card.querySelectorAll('button')].find((b) => {labels}.includes((b.textContent || '').trim())) : null;
  if (!button || button.disabled) return false;
  button.click();
  return true;
}})()"""


def _text(facts: dict[str, object], key: str) -> str:
    value = facts[key]
    assert isinstance(value, str), (key, facts)
    return value


def _number(facts: dict[str, object], key: str) -> float:
    value = facts[key]
    assert isinstance(value, int | float) and not isinstance(value, bool), (key, facts)
    return float(value)


@contextmanager
def _card_page(
    status: dict[str, object],
    *,
    locale: str | None = None,
    viewport: Viewport | None = None,
) -> Iterator[tuple[ChromeMcpClient, McpPage, str]]:
    """Settings > System with the faked shell in the page, in ``locale`` and at ``viewport`` when given.

    ``status`` is what ``privacy_curtain_status`` answers until the shell announces another one. The language cookie of the
    shared browser profile is handed back as it was when the block ends.
    """
    api_url = get_e2e_api_url()
    system_url = f"{get_e2e_ui_url().rstrip('/')}/settings/system"
    prepare_e2e_ui_session(api_url)
    warm_ui_route("/settings")
    warm_ui_route("/settings/system", timeout_sec=_warm_ui_parallel_wait_sec(180.0))
    with open_settings_subroute("/settings/system", timeout_ms=120_000) as (client, page):
        client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
        dismiss_blocking_modals(client, page)
        previous_locale = read_locale_cookie(client, page)
        if locale is not None:
            set_locale_cookie(client, page, locale)
        try:
            # The shim must exist before the page's own scripts run, so it is registered for new documents and the page is
            # reloaded; the registration lasts as long as this session, which stays open for the whole check. The browser
            # only runs a session's new-document scripts while that session has the Page domain enabled.
            with page_devtools_session(page) as session:
                session.call("Page.enable", {})
                session.call("Page.addScriptToEvaluateOnNewDocument", {"source": _shell_shim(status)})
                # Pinning a size reloads the page at that size, which is the reload the shim needs.
                pinned: AbstractContextManager[None] = (
                    nullcontext() if viewport is None else emulated_viewport(client, page, viewport, page_url=system_url)
                )
                with pinned:
                    if viewport is None:
                        reload_mcp_page(client, page, timeout_ms=120_000)
                    yield client, page, system_url
        finally:
            if locale is not None:
                set_locale_cookie(client, page, previous_locale)


def _wait_card(
    client: ChromeMcpClient, page: McpPage, system_url: str, *, failure_row: bool, reread: bool = False, timeout_sec: float = 60.0
) -> dict[str, object]:
    facts = wait_for_state(
        client,
        page,
        _card_state_js(failure_row=failure_row, reread=reread),
        timeout_sec=_warm_ui_parallel_wait_sec(timeout_sec),
        page_url=system_url,
    )
    assert facts.get("ready") is True, json.dumps(facts, indent=2, ensure_ascii=False)
    return facts


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("locale", _LOCALES)
def test_chrome_ui_privacy_curtain_card_shows_and_clears_relock_failure(locale: str) -> None:
    """A recorded re-lock failure is visible in the page's language; a recovered shell clears it without a reload."""
    with _card_page({"active": True, "relockError": _RELOCK_FAILURE}, locale=locale) as (client, page, system_url):
        shown = _wait_card(client, page, system_url, failure_row=True, timeout_sec=180.0)
        assert _text(shown, "cardHeading") == locale_text(locale, "settings", "privacyCurtain", "title"), shown
        assert _text(shown, "rowTitle") == locale_text(locale, "settings", "privacyCurtain", "relockFailedTitle"), shown
        assert _text(shown, "rowMessage") == _RELOCK_FAILURE, shown

        assert client.evaluate(page, _announce_js({"active": False, "relockError": None})) is True
        cleared = _wait_card(client, page, system_url, failure_row=False, reread=True)
        assert cleared["rowMessage"] is None, cleared


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_chrome_ui_privacy_curtain_card_shows_a_failure_reported_while_open_as_plain_text() -> None:
    """The shell's error output reaches the open card as text: no element is made from it and no script runs."""
    with _card_page(_HEALTHY) as (client, page, system_url):
        _wait_card(client, page, system_url, failure_row=False, timeout_sec=180.0)

        assert client.evaluate(page, _announce_js({"active": True, "relockError": _MARKUP_FAILURE})) is True
        shown = _wait_card(client, page, system_url, failure_row=True, reread=True)
        assert _text(shown, "rowMessage") == _MARKUP_FAILURE, shown
        assert shown["rowMessageElements"] == 0, shown
        assert shown["injected"] is False, shown
        titles = _any_locale("privacyCurtain", "relockFailedTitle")
        assert _text(shown, "rowTitle") in titles, shown


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize(("screen", "viewport"), _PHONE_SCREENS, ids=[name for name, _ in _PHONE_SCREENS])
def test_chrome_ui_privacy_curtain_card_failure_row_fits_the_screen(screen: str, viewport: Viewport) -> None:
    """On a phone the row sits inside the card and the screen, and showing it adds no sideways scroll to the page."""
    with _card_page({"active": True, "relockError": _LONG_TOKEN_FAILURE}, viewport=viewport) as (client, page, system_url):
        shown = _wait_card(client, page, system_url, failure_row=True, timeout_sec=180.0)
        # The readings are the evidence: ``-rP`` shows them for a passing node, a failure shows them with its message.
        print(f"{screen}: { ({key: shown[key] for key in _LAYOUT_READINGS}) }")  # noqa: T201
        assert _number(shown, "viewportWidth") == viewport.width, shown
        assert _text(shown, "rowMessage") == _LONG_TOKEN_FAILURE, shown
        assert _number(shown, "rowLeft") >= 0, shown
        assert _number(shown, "rowRight") <= viewport.width, shown
        assert _number(shown, "rowRight") <= _number(shown, "clipperRight") + 1, f"the card clips the row: {shown}"
        assert _number(shown, "rowOverflowPx") <= 1, f"the long token spills out of the row: {shown}"

        assert client.evaluate(page, _announce_js(_HEALTHY)) is True
        without_row = _wait_card(client, page, system_url, failure_row=False, reread=True)
        baseline = max(_number(without_row, "documentScrollWidth"), viewport.width)
        assert _number(shown, "documentScrollWidth") <= baseline, f"the failure row widens the page: {shown} vs {without_row}"


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_chrome_ui_privacy_curtain_card_release_button_clears_the_failure() -> None:
    """Releasing the curtain from the card asks the shell to hide it once and drops the failure row."""
    with _card_page({"active": True, "relockError": _RELOCK_FAILURE}) as (client, page, system_url):
        _wait_card(client, page, system_url, failure_row=True, timeout_sec=180.0)

        assert client.evaluate(page, _click_release_js()) is True, "the card offers no enabled release button"
        released = _wait_card(client, page, system_url, failure_row=False)
        assert released["hideCalls"] == 1, released
