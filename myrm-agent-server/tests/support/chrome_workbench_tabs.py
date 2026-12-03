"""Open a tab of the workbench the way a user does, and the page steps the workbench tabs' Chrome E2E files share.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: Chrome MCP CDP test infrastructure: page driver, state waits)
- tests.support.chrome_workspace_files::locale_labels (POS: the text of a UI string in every shipped language)

[OUTPUT]
- WORKBENCH_PANEL: the script expression of the open tab's panel
- open_workbench_tab: open a tab of the workbench from the menu, or switch to it once the workbench is open

[POS]
The workbench is closed until the user opens it from the "More" menu of the nav rail; the Files and Terminal tab scenarios
all start there, so the walk to the menu is written once.
"""

from __future__ import annotations

import json

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, _warm_ui_parallel_wait_sec, wait_for_state
from tests.support.chrome_workspace_files import locale_labels

_WAIT_BASE_SEC = 90.0

# The Files panel stays mounted (hidden) behind the other tabs, so the open tab's panel is the one that is not hidden.
WORKBENCH_PANEL = "document.querySelector('[role=\"tabpanel\"]:not([hidden])')"

# On a phone-width window the rail sits in a drawer that the "Show Sidebar" button opens first. Each step toggles
# something, so each is taken once, and the pointer events of a real press are replayed because Radix opens a menu on
# pointerdown, which a bare click() never sends.
_OPEN_TAB = """(() => {
  const labels = __LABELS__;
  const steps = (window.__e2eOpenTabSteps = window.__e2eOpenTabSteps ?? []);
  const isHydrated = (el) => Boolean(el) && Object.keys(el).some((key) => key.startsWith('__reactProps'));
  const shown = (el) => {
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && box.right > 0 && box.left < window.innerWidth;
  };
  const pressOnce = (step, el) => {
    if (!steps.includes(step)) {
      const opts = { bubbles: true, cancelable: true, composed: true, button: 0, detail: 1, view: window };
      steps.push(step);
      el.dispatchEvent(new PointerEvent('pointerdown', { ...opts, pointerId: 1, isPrimary: true }));
      el.dispatchEvent(new MouseEvent('mousedown', opts));
      el.dispatchEvent(new PointerEvent('pointerup', { ...opts, pointerId: 1, isPrimary: true }));
      el.dispatchEvent(new MouseEvent('mouseup', opts));
      el.dispatchEvent(new MouseEvent('click', opts));
    }
    return { ready: false, steps };
  };
  const tab = document.querySelector('[role="tab"][id$="-tab-__TAB__"]');
  if (tab) {
    tab.click();
    return { ready: Boolean(__READY__), steps };
  }
  const entry = Array.from(document.querySelectorAll('[data-testid="nav-more-menu"] [role^="menuitem"]')).find((el) =>
    labels.entry.includes(el.querySelector('span')?.textContent?.trim() ?? ''),
  );
  if (entry) return pressOnce('entry', entry);
  const more = document.querySelector('[data-testid="nav-more-trigger"]');
  if (isHydrated(more) && shown(more)) return pressOnce('more', more);
  const opener = Array.from(document.querySelectorAll('button')).find((el) =>
    labels.opener.includes(el.getAttribute('aria-label') ?? ''),
  );
  if (isHydrated(opener) && shown(opener)) return pressOnce('opener', opener);
  return { ready: false, steps, width: window.innerWidth };
})()"""


def open_workbench_tab(client: ChromeMcpClient, page: McpPage, tab: str, ready: str) -> float:
    """Open the workbench tab ``tab`` (``files``, ``terminal``, ``worktrees``) and wait until the script expression ``ready``
    holds; the seconds that each later wait on the page is given.

    The first call walks the menu and asserts it did, so a tab that came up some other way is not taken for the user's path;
    a later call, with the workbench open, only switches to the tab.
    """
    labels = {"opener": locale_labels("layout", "showSidebar"), "entry": locale_labels("workbench", "hudTrigger")}
    script = _OPEN_TAB.replace("__TAB__", tab).replace("__READY__", ready).replace("__LABELS__", json.dumps(labels))
    wait_sec = _warm_ui_parallel_wait_sec(_WAIT_BASE_SEC)
    opened = wait_for_state(client, page, script, timeout_sec=wait_sec)
    assert "entry" in (opened.get("steps") or []), f"the {tab} tab did not come from the workbench entry of the menu: {opened}"
    return wait_sec
