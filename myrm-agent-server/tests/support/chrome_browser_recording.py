"""The browser recording control of the chat page, pressed as a user does, and what the page shows of it.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)

[OUTPUT]
- open_recording_panel(): wait until the page offers the recording toggle (it shows once the chat's browser is active), press
  it, and wait until the panel offers to start
- press_start_recording(): press the panel's start button; fails when the panel offers none
- wait_for_refused_start(): the panel once it is back to offering a start and shows the error the server answered with

[POS]
Used by tests/e2e/test_browser_recording_stuck_page_chrome_e2e.py. The toggle and the panel carry no test id, so each is found
by the classes that place it on the page (the toggle bottom right, the panel above it). The file history and the desktop toggles
sit in the same place, so the toggle is the one of them that shows the circle icon. The panel's start button is the one button of
it that is filled with the destructive colour, and a panel that records shows a pulsing dot in its header instead of it.
"""

from __future__ import annotations

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, wait_for_state

_PANEL_APPEARS_TIMEOUT_SEC = 90.0
_UI_TIMEOUT_SEC = 30.0

_FIND_TOGGLE_JS = (
    "[...document.querySelectorAll('button.fixed.bottom-24.right-6')].find((b) => b.querySelector('svg.lucide-circle'))"
)

_READ_UI_JS = """(() => {
  const toggle = __TOGGLE__;
  const panel = document.querySelector('div.fixed.right-4.bottom-36');
  const start = panel ? [...panel.querySelectorAll('button')].find((b) => b.classList.contains('bg-destructive')) : null;
  return {
    toggle: Boolean(toggle),
    panel: Boolean(panel),
    canStart: Boolean(start),
    recording: Boolean(panel?.querySelector('span.animate-pulse')),
    error: panel?.querySelector('span.text-destructive-text')?.textContent ?? null,
  };
})()""".replace("__TOGGLE__", _FIND_TOGGLE_JS)

# The toggle opens the panel and closes it again, so it is pressed only while the panel is shut.
_PRESS_TOGGLE_JS = (
    f"(() => {{ const b = {_FIND_TOGGLE_JS}; "
    "if (b && !document.querySelector('div.fixed.right-4.bottom-36')) { b.click(); } "
    "return { ready: Boolean(b) }; })()"
)
_PRESS_START_JS = """(() => {
  const panel = document.querySelector('div.fixed.right-4.bottom-36');
  const start = panel ? [...panel.querySelectorAll('button')].find((b) => b.classList.contains('bg-destructive')) : null;
  start?.click();
  return { ready: Boolean(start) };
})()"""


def _ui_when(condition: str) -> str:
    """An expression that reads the recording control and is ready once ``condition`` (over ``ui``) holds."""
    return f"(() => {{ const ui = {_READ_UI_JS}; return {{ ...ui, ready: {condition} }}; }})()"


def open_recording_panel(client: ChromeMcpClient, page: McpPage) -> None:
    """Wait for the recording toggle (it shows once the chat's browser is active), press it, and wait for a panel to start."""
    wait_for_state(client, page, _ui_when("ui.toggle"), timeout_sec=_PANEL_APPEARS_TIMEOUT_SEC)
    wait_for_state(client, page, _PRESS_TOGGLE_JS, timeout_sec=_UI_TIMEOUT_SEC)
    wait_for_state(client, page, _ui_when("ui.panel && ui.canStart && ui.error === null"), timeout_sec=_UI_TIMEOUT_SEC)


def press_start_recording(client: ChromeMcpClient, page: McpPage) -> None:
    wait_for_state(client, page, _PRESS_START_JS, timeout_sec=_UI_TIMEOUT_SEC)


def wait_for_refused_start(client: ChromeMcpClient, page: McpPage, *, timeout_sec: float) -> dict[str, object]:
    """The panel after the server refused the start: it offers a start again and shows the refusal."""
    return wait_for_state(client, page, _ui_when("ui.panel && ui.canStart && ui.error !== null"), timeout_sec=timeout_sec)
