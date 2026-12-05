"""Chrome E2E: uninstalling a plugin pauses the scheduled tasks that name it, and the toast lists them.

Real user flow on /settings/skills: an imported plugin whose one MCP server is called ``ai`` has five scheduled tasks around it.
Three name the plugin or the server as a word ("AI news digest", a prompt that runs the plugin, a name with one very long
token); two only hold the letters inside other words ("Daily weather digest", "Email triage"). The user opens Manage Plugins,
uninstalls the plugin and confirms: the three tasks that name it must be paused and listed in the toast, the other two must stay
active, and none may be deleted. One node per language and per screen (``SCREENS``: desktop, a 390 px phone and a 320 px one),
because the toast's description is two stacked lines whose length differs by language and whose room differs by screen.

The plugin is seeded through the real config API and the tasks through the real cron API (no LLM, no zip upload), so the
dialog, the DELETE request and the toast run against the real backend. The toast is read for its words (taken from the locale
files) and for its layout, which no unit test renders; the two dialogs are read for whether they fit the screen.
"""

from __future__ import annotations

import json
import re
from contextlib import nullcontext

import pytest

from tests.support.chrome_mcp_e2e import (
    SCREENS,
    ChromeMcpClient,
    McpPage,
    Viewport,
    emulated_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_plugin_manager import open_plugin_manager, seed_plugin_mcp_servers
from tests.support.context_compaction_e2e import (
    ensure_locale,
    locale_fragments,
    locale_text,
    read_locale_cookie,
    set_locale_cookie,
)
from tests.support.context_compaction_ui import record_toasts, wait_for_toast

_SCREENS = [pytest.param(size, id=name) for name, size in SCREENS]
_PLUGIN_NAME = "e2e-cron-plugin"
_SERVER_NAME = "ai"
# Once a year, so no run starts while the test is open.
_RARE_SCHEDULE = {"kind": "cron", "expr": "0 4 1 1 *", "tz": "UTC"}
# A token no line break can fall in, which makes a name close to the 200 characters the cron API accepts.
_UNBROKEN = "_".join(["unbroken"] * 21)
# (name, prompt, paused by the uninstall)
_JOBS = (
    ("AI news digest", "Summarize today's headlines.", True),  # the name holds the server's name as a word
    ("Weekly digest", f"Run the {_PLUGIN_NAME} export.", True),  # the prompt holds the plugin's name as a word
    (f"ai {_UNBROKEN}", "Summarize the long names.", True),  # the toast has to wrap this name, not let it run out of the toast
    ("Daily weather digest", "Summarize the forecast.", False),  # "ai" only inside "Daily"
    ("Email triage", "Sort the inbox.", False),  # "ai" only inside "Email"
)
_MANAGER_KEYS = ("settings", "plugins", "manager")

_UNINSTALL_ICON_JS = """((plugin, label, press) => {
  const dialog = Array.from(document.querySelectorAll('[role="dialog"]')).find((node) =>
    /Manage Plugins|管理插件|插件管理/.test(node.textContent || ''));
  const name = dialog ? Array.from(dialog.querySelectorAll('p')).find((p) => (p.textContent || '').trim() === plugin) : null;
  const row = name ? name.closest('div.rounded-xl') : null;
  const button = row ? Array.from(row.querySelectorAll('button[aria-label]')).find((b) => b.getAttribute('aria-label') === label) : null;
  if (press && button) button.click();
  return { ready: !!button, err: dialog ? 'plugin-row-not-found' : 'manager-dialog-not-found' };
})"""

_CONFIRM_JS = """((label, press) => {
  const dialog = document.querySelector('[role="alertdialog"]');
  const text = dialog ? (dialog.textContent || '').replace(/\\s+/g, ' ').trim() : '';
  const button = dialog ? Array.from(dialog.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === label) : null;
  if (press && button) button.click();
  return { ready: !!button, text };
})"""

_PLUGIN_GONE_JS = """((plugin) => {
  const dialog = Array.from(document.querySelectorAll('[role="dialog"]')).find((node) =>
    /Manage Plugins|管理插件|插件管理/.test(node.textContent || ''));
  return { ready: !!dialog && !(dialog.textContent || '').includes(plugin) };
})"""

# Whether a dialog sits wholly inside the screen and holds its content without a sideways scroll.
_DIALOG_FIT_JS = """((kind) => {
  const dialog = kind === 'confirm'
    ? document.querySelector('[role="alertdialog"]')
    : Array.from(document.querySelectorAll('[role="dialog"]')).find((node) => /Manage Plugins|管理插件|插件管理/.test(node.textContent || ''));
  if (!dialog) return { ready: false, err: 'dialog-not-found' };
  const box = dialog.getBoundingClientRect();
  return {
    ready: true,
    insideScreen: box.left >= 0 && box.right <= window.innerWidth && box.top >= 0 && box.bottom <= window.innerHeight,
    overflowsSideways: dialog.scrollWidth > dialog.clientWidth + 1,
    box: { left: Math.round(box.left), right: Math.round(box.right), width: Math.round(box.width), height: Math.round(box.height) },
    screen: { width: window.innerWidth, height: window.innerHeight },
  };
})"""

# The description is two block lines (what was removed, then what was paused); the toast must hold them stacked, wholly inside
# its own box and inside the screen, however long a task's name is.
_TOAST_LAYOUT_JS = """((marker) => {
  const toast = Array.from(document.querySelectorAll('[data-sonner-toast]')).find((el) => (el.textContent || '').includes(marker));
  if (!toast) return { ready: false, err: 'toast-not-found' };
  const lines = Array.from(toast.querySelectorAll('span.block'));
  const box = toast.getBoundingClientRect();
  const rects = lines.map((el) => el.getBoundingClientRect());
  const insideScreen = box.left >= 0 && box.right <= window.innerWidth && box.top >= 0 && box.bottom <= window.innerHeight;
  return {
    ready: toast.getAttribute('data-mounted') === 'true' && lines.length === 2 && insideScreen,
    lines: lines.length,
    stacked: rects.length === 2 && rects[0].bottom <= rects[1].top + 1,
    insideToast: rects.every((r) => r.left >= box.left - 1 && r.right <= box.right + 1 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1),
    clipped: lines.some((el) => el.scrollWidth > el.clientWidth + 1),
    toast: { x: Math.round(box.x), y: Math.round(box.y), width: Math.round(box.width), height: Math.round(box.height) },
    lineBoxes: rects.map((r) => ({ left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width) })),
    screen: { width: window.innerWidth, height: window.innerHeight },
  };
})"""


def _wording(locale: str, *path: str) -> str:
    return locale_text(locale, *_MANAGER_KEYS, *path)


def _fragments(locale: str, *path: str) -> list[str]:
    return locale_fragments(locale, *_MANAGER_KEYS, *path)


def _create_job(name: str, prompt: str) -> str:
    created = http_json(
        "POST",
        f"{get_e2e_api_url()}/api/v1/cron/",
        {"name": name, "schedule": _RARE_SCHEDULE, "prompt": prompt},
    )
    assert isinstance(created, dict), created
    job_id = created.get("id")
    assert isinstance(job_id, str), created
    return job_id


def _job_statuses() -> dict[str, str]:
    listing = http_json("GET", f"{get_e2e_api_url()}/api/v1/cron/?limit=200")
    assert isinstance(listing, dict), listing
    items = listing.get("items")
    assert isinstance(items, list), listing
    return {str(item["name"]): str(item["status"]) for item in items}


def _delete_jobs(job_ids: list[str]) -> None:
    for job_id in job_ids:
        http_json("DELETE", f"{get_e2e_api_url()}/api/v1/cron/{job_id}", expected_statuses=frozenset({204, 404}))


def _evaluated(client: ChromeMcpClient, page: McpPage, script: str) -> dict[str, object]:
    state = client.evaluate(page, script, timeout_sec=20.0)
    assert isinstance(state, dict), state
    return state


def _assert_dialog_fits(client: ChromeMcpClient, page: McpPage, kind: str) -> None:
    """The ``manager`` or ``confirm`` dialog sits inside the screen and needs no sideways scroll."""
    fit = _evaluated(client, page, f"({_DIALOG_FIT_JS})({json.dumps(kind)})")
    print(f"[plugin-uninstall-e2e] {kind} dialog fit: {fit}")
    assert fit.get("insideScreen") is True, f"the {kind} dialog runs off the screen: {fit}"
    assert fit.get("overflowsSideways") is False, f"the {kind} dialog needs a sideways scroll: {fit}"


def _press_uninstall_icon(client: ChromeMcpClient, page: McpPage, locale: str) -> None:
    label = _wording(locale, "actions", "uninstall")

    def script(press: bool) -> str:
        return f"({_UNINSTALL_ICON_JS})({json.dumps(_PLUGIN_NAME)}, {json.dumps(label)}, {json.dumps(press)})"

    ready = wait_for_state(client, page, script(False), timeout_sec=60.0)
    _assert_dialog_fits(client, page, "manager")
    assert _evaluated(client, page, script(True)).get("ready") is True, ready


def _confirm_uninstall(client: ChromeMcpClient, page: McpPage, locale: str) -> None:
    """Read the confirmation (it must say the tasks are paused, not deleted) and press its Uninstall button."""
    label = _wording(locale, "actions", "uninstall")

    def script(press: bool) -> str:
        return f"({_CONFIRM_JS})({json.dumps(label)}, {json.dumps(press)})"

    opened = wait_for_state(client, page, script(False), timeout_sec=30.0)
    before_name, after_name = _fragments(locale, "confirm", "description")
    assert f"{before_name}{_PLUGIN_NAME}{after_name}" in str(opened.get("text")), opened
    _assert_dialog_fits(client, page, "confirm")
    assert _evaluated(client, page, script(True)).get("ready") is True, opened


def _assert_toast_lists_the_paused_tasks(client: ChromeMcpClient, page: McpPage, page_url: str, locale: str) -> None:
    shown, values = wait_for_toast(client, page, page_url, _fragments(locale, "success", "summary"))
    text = shown["text"]
    print(f"[plugin-uninstall-e2e] toast ({locale}): {text}")
    assert values == ["1", "0"], f"one server removed and no agent unbound: {shown}"
    assert _wording(locale, "success", "uninstalled") in text, shown
    for name, _prompt, paused in _JOBS:
        assert (name in text) is paused, f"{name!r} {'must' if paused else 'must not'} be listed: {shown}"
    names_tail = re.split(r"\{names\}", _wording(locale, "success", "pausedTasks"))[1]
    assert names_tail in text, shown

    layout = wait_for_state(client, page, f"({_TOAST_LAYOUT_JS})({json.dumps(_JOBS[0][0])})", timeout_sec=45.0)
    print(f"[plugin-uninstall-e2e] toast layout ({locale}): {layout}")
    assert layout.get("stacked") is True, f"the two lines of the description overlap: {layout}"
    assert layout.get("insideToast") is True, f"a line of the description runs out of the toast: {layout}"
    assert layout.get("clipped") is False, f"a line of the description is wider than its box: {layout}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("viewport", _SCREENS)
@pytest.mark.parametrize("locale", ["en", "zh"])
def test_uninstall_pauses_the_tasks_that_name_the_plugin_and_the_toast_lists_them(locale: str, viewport: Viewport | None) -> None:
    """Real user flow: Manage Plugins > Uninstall > confirm pauses three of five tasks, and the toast names exactly those three."""
    api_url = get_e2e_api_url()
    page_url = f"{get_e2e_ui_url().rstrip('/')}/settings/skills"
    prepare_e2e_ui_session(api_url)
    seed_plugin_mcp_servers(_PLUGIN_NAME, {_SERVER_NAME: True})
    job_ids = [_create_job(name, prompt) for name, prompt, _paused in _JOBS]
    try:
        assert {name: _job_statuses().get(name) for name, _prompt, _paused in _JOBS} == {
            name: "active" for name, _prompt, _paused in _JOBS
        }, "the tasks must all be active before the uninstall"

        warm_ui_route("/settings/skills")
        with open_settings_subroute("/settings/skills", timeout_ms=120_000) as (client, page):
            # The language lives in the browser profile and outlasts the node: hand the cookie back as it was found.
            profile_locale = read_locale_cookie(client, page)
            try:
                with emulated_viewport(client, page, viewport, page_url=page_url) if viewport else nullcontext():
                    ensure_locale(client, page, locale, page_url=page_url)
                    open_plugin_manager(client, page)
                    record_toasts(client, page)
                    _press_uninstall_icon(client, page, locale)
                    _confirm_uninstall(client, page, locale)
                    _assert_toast_lists_the_paused_tasks(client, page, page_url, locale)

                    gone = wait_for_state(client, page, f"({_PLUGIN_GONE_JS})({json.dumps(_PLUGIN_NAME)})", timeout_sec=30.0)
                    assert gone.get("ready") is True, gone
            finally:
                set_locale_cookie(client, page, profile_locale)

        statuses = _job_statuses()
        for name, _prompt, paused in _JOBS:
            assert statuses.get(name) == ("paused" if paused else "active"), f"{name!r} after the uninstall: {statuses}"
        installed = http_json("GET", f"{api_url}/api/v1/plugins/import/installed")
        assert isinstance(installed, list) and all(plugin.get("name") != _PLUGIN_NAME for plugin in installed), installed
    finally:
        _delete_jobs(job_ids)
