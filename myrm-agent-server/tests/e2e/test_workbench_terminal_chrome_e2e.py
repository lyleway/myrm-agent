"""Chrome E2E: the Terminal tab of the workbench is a real shell that belongs to the chat and outlives the tab.

Real chain, no mock of product logic: the tab asks ``GET /api/v1/terminal/availability``, opens a shell through
``POST /api/v1/terminal/sessions``, and the emulator watches and types into it over the terminal WebSocket. The page is
driven by what a person does: the menu opens the workbench, keys go into the emulator's own input, and what the person reads
is the emulator's screen. One scenario per node:

- the shell starts in the chat's workspace, runs what is typed, and is the same shell when the person leaves the tab and
  comes back (its variable is still set, its earlier output is on the screen again, no second shell was opened);
- a shell that exits leaves its screen readable and offers a new one, "End terminal" lets the shell go, back to the empty
  tab, and its start button opens a shell again.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_workbench_terminal_chrome_e2e.py
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_workbench_tabs import WORKBENCH_PANEL, open_workbench_tab
from tests.support.chrome_workspace_files import SeededChat, locale_labels, open_chat_page, seed_chat_with_files

_SCREEN = f"({WORKBENCH_PANEL})?.querySelector('.xterm-rows')"
_MARKER_FILE = "term-e2e-marker.txt"

# What a keyboard does to the emulator: it listens to the input of its own hidden textarea, and a carriage return in the
# text is the Enter key. The shell sees the typed bytes exactly as the person's keyboard would send them.
_TYPE_JS = """((text) => {
  const input = document.querySelector('[role="tabpanel"] .xterm-helper-textarea');
  if (!input) return { ok: false, err: 'no-emulator-input' };
  input.focus();
  input.dispatchEvent(new InputEvent('input', { data: text, inputType: 'insertText', bubbles: true, cancelable: true }));
  return { ok: true };
})"""


def _screen_has_js(*needles: str, absent: Sequence[str] = ()) -> str:
    """The text of the emulator's screen, ready once it holds every needle and none of ``absent`` (with no needle: once it
    shows anything). ``absent`` tells a screen that was swapped for the new shell's from the old one still on show."""
    return f"""(() => {{
  const text = {_SCREEN}?.innerText ?? '';
  const wanted = {json.dumps(list(needles))};
  const gone = {json.dumps(list(absent))};
  const holds = wanted.length ? wanted.every((needle) => text.includes(needle)) : text.trim().length > 0;
  return {{ ready: holds && gone.every((old) => !text.includes(old)), text }};
}})()"""


def _control_js(names: Sequence[str], *, press: bool) -> str:
    """A poll for the first button of the tab whose text or label is one of ``names``, ready once there is one; with
    ``press`` it is pressed as well."""
    return f"""(() => {{
  const wanted = {json.dumps(list(names))};
  const control = Array.from(({WORKBENCH_PANEL})?.querySelectorAll('button') ?? []).find((el) =>
    wanted.some((name) => ((el.textContent || '') + ' ' + (el.getAttribute('aria-label') || '')).includes(name)),
  );
  if (control && {json.dumps(press)}) control.click();
  return {{ ready: Boolean(control), panel: (({WORKBENCH_PANEL})?.innerText ?? 'no-panel').slice(0, 300) }};
}})()"""


def _type(client: ChromeMcpClient, page: McpPage, line: str) -> None:
    typed = client.evaluate(page, f"({_TYPE_JS})({json.dumps(line + chr(13))})", timeout_sec=15.0)
    assert isinstance(typed, dict) and typed.get("ok") is True, typed


def _sessions(api_url: str, chat: SeededChat) -> list[dict[str, object]]:
    answered = http_json("GET", f"{api_url}/api/v1/terminal/sessions?chat_id={chat.chat_id}")
    assert isinstance(answered, list), answered
    assert all(isinstance(entry, dict) for entry in answered), answered
    return answered


def _running(sessions: Sequence[dict[str, object]]) -> list[dict[str, object]]:
    return [entry for entry in sessions if entry.get("exit_code") is None]


@contextmanager
def _terminal_chat(scenario: str) -> Iterator[tuple[str, SeededChat]]:
    """A seeded chat on a server that offers terminals; every terminal the scenario left is ended at the end."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    availability = http_json("GET", f"{api_url}/api/v1/terminal/availability")
    assert isinstance(availability, dict) and availability.get("available") is True, (
        f"{scenario}: this server offers no terminal, so the tab would show the command console: {availability}"
    )
    chat = seed_chat_with_files(api_url, get_e2e_ui_url(), {_MARKER_FILE: "marker\n"})
    try:
        yield api_url, chat
    finally:
        for entry in _sessions(api_url, chat):
            http_json("DELETE", f"{api_url}/api/v1/terminal/sessions/{entry['id']}")


def _open_terminal(client: ChromeMcpClient, page: McpPage) -> float:
    """The Terminal tab opened from the menu. A chat with no shell gets one as the tab opens, with no press of a button, so
    this returns once that shell has drawn something."""
    wait_sec = open_workbench_tab(client, page, "terminal", "true")
    wait_for_state(client, page, _screen_has_js(), timeout_sec=wait_sec)
    return wait_sec


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_terminal_tab_runs_the_shell_of_the_chat_workspace_and_keeps_it_when_the_tab_is_left() -> None:
    with _terminal_chat("shell of the chat") as (api_url, chat), open_chat_page(chat) as (client, page):
        wait_sec = _open_terminal(client, page)
        started = _sessions(api_url, chat)
        assert len(_running(started)) == 1, f"opening the tab must open exactly one shell: {started}"

        _type(client, page, "ls")
        wait_for_state(client, page, _screen_has_js(_MARKER_FILE), timeout_sec=wait_sec)

        _type(client, page, "export E2E_TERM_STATE=live")
        _type(client, page, "echo first-$((6*7))")
        wait_for_state(client, page, _screen_has_js("first-42"), timeout_sec=wait_sec)

        # Leave the tab and come back: the panel is mounted anew and has to find the same shell again.
        open_workbench_tab(client, page, "files", "true")
        open_workbench_tab(client, page, "terminal", "true")
        wait_for_state(client, page, _screen_has_js("first-42"), timeout_sec=wait_sec)

        _type(client, page, "echo $E2E_TERM_STATE-$((1+1))")
        wait_for_state(client, page, _screen_has_js("live-2"), timeout_sec=wait_sec)

        after = _sessions(api_url, chat)
        assert [entry["id"] for entry in _running(after)] == [entry["id"] for entry in _running(started)], (
            f"coming back opened another shell instead of finding the first: {started} -> {after}"
        )


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_an_exited_shell_offers_a_new_one_and_end_terminal_lets_the_shell_go() -> None:
    new, end, empty, start = (locale_labels("terminal", key) for key in ("newAction", "endAction", "emptyTitle", "startAction"))
    with _terminal_chat("end of a shell") as (api_url, chat), open_chat_page(chat) as (client, page):
        wait_sec = _open_terminal(client, page)

        _type(client, page, "echo before-exit-$((6*7))")
        wait_for_state(client, page, _screen_has_js("before-exit-42"), timeout_sec=wait_sec)
        _type(client, page, "exit")
        wait_for_state(client, page, _control_js(new, press=False), timeout_sec=wait_sec)
        # The screen of the shell that ended stays readable next to the offer of a new one.
        wait_for_state(client, page, _screen_has_js("before-exit-42"), timeout_sec=wait_sec)
        ended = _sessions(api_url, chat)
        assert ended and not _running(ended), f"the shell that exited must not be listed as running: {ended}"

        wait_for_state(client, page, _control_js(new, press=True), timeout_sec=wait_sec)
        wait_for_state(client, page, _screen_has_js(absent=("before-exit-42",)), timeout_sec=wait_sec)
        _type(client, page, "echo second-$((6*7))")
        wait_for_state(client, page, _screen_has_js("second-42"), timeout_sec=wait_sec)
        assert len(_running(_sessions(api_url, chat))) == 1

        wait_for_state(client, page, _control_js(end, press=True), timeout_sec=wait_sec)
        text_of_empty_tab = f"(() => {{ const text = ({WORKBENCH_PANEL})?.innerText ?? ''; return {{ ready: {json.dumps(empty)}.some((title) => text.includes(title)), text }}; }})()"
        wait_for_state(client, page, text_of_empty_tab, timeout_sec=wait_sec)
        remaining = _sessions(api_url, chat)
        assert not _running(remaining), f"End terminal must stop the shell: {remaining}"

        wait_for_state(client, page, _control_js(start, press=True), timeout_sec=wait_sec)
        wait_for_state(client, page, _screen_has_js(absent=("second-42",)), timeout_sec=wait_sec)
        _type(client, page, "echo third-$((6*7))")
        wait_for_state(client, page, _screen_has_js("third-42"), timeout_sec=wait_sec)
        assert len(_running(_sessions(api_url, chat))) == 1
