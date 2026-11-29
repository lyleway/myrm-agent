"""Chrome E2E: the Busy Input Behavior picked in the agent Capabilities tab is stored and shown again.

Run:
  ./myrm-dev test --detach -m chrome_e2e <this file>::<node>

The composer can only follow an agent's chosen Busy Input Behavior if the server keeps it, so the whole path is walked on
the real page and API (test_agent_busy_input_mode_edit_persists_via_ui):
  T1 - A fresh agent stores no mode; the editor offers Redirect, Steer and Queue with Redirect selected.
  T2 - Choosing Queue unlocks Save, and Save sends the choice through PUT.
  T3 - GET /user-agents/{id} reports ``queue``, the value the page sent.
  T4 - After a page reload the editor shows Queue selected.
  T5 - Cleanup removes the agent.

The same mode must also survive every other way an agent is written, so the API alone is walked too
(test_agent_busy_input_mode_survives_update_clone_and_clear):
  A1 - Create stores the mode it is given, and an update that does not mention the mode keeps it.
  A2 - An unknown mode is refused with 422 and stores nothing.
  A3 - A clone carries the mode over, and each of the three modes reads back after it is saved.
  A4 - An explicit null clears the mode and leaves the clone's alone.
"""

from __future__ import annotations

import json
import time
import uuid

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    http_json_once,
    open_settings_subroute,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_for_state,
    warm_ui_route,
)

_EDIT_PATH = "/settings/agents?agentId="
# The order the three buttons render in (BUSY_INPUT_OPTIONS in AgentCapabilitiesTabSections.tsx); labels are localized, the order is not.
_BUTTON_ORDER = ("redirect", "steer", "queue")

_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""

# Locates the Busy Input Behavior card; the chosen button is the one that carries ``border-primary``.
_BUSY_BUTTONS_JS = """const heading = Array.from(document.querySelectorAll('h4')).find((el) =>
    /Busy Input Behavior|忙时输入行为/.test(el.textContent || ''),
  );
  const card = heading ? heading.closest('div.rounded-xl') : null;
  const buttons = card ? Array.from(card.querySelectorAll('button')) : [];
  const selected = () => buttons.findIndex((b) => b.classList.contains('border-primary'));"""

# Opens the Capabilities tab and reports which behavior is selected. ``bodyLength`` keeps wait_for_state from reading the
# page as blank and healing it through a reload that would wipe the editor state.
_PROBE_JS = """(() => {
  const bodyLength = (document.body?.innerText || '').length;
  const tab = document.querySelector('[data-testid="agent-tab-capabilities"]');
  if (!tab) return { ready: false, reason: 'no-capabilities-tab', bodyLength };
  tab.click();
  __BUSY_BUTTONS__
  if (buttons.length !== 3) return { ready: false, reason: 'busy-input-buttons-missing', bodyLength };
  return { ready: true, selected: selected(), bodyLength };
})()""".replace("__BUSY_BUTTONS__", _BUSY_BUTTONS_JS)

_CHOOSE_JS = """(() => {
  __BUSY_BUTTONS__
  if (buttons.length !== 3) return { ok: false, reason: 'busy-input-buttons-missing' };
  buttons[__INDEX__].click();
  return new Promise((resolve) => setTimeout(() => {
    const section = document.querySelector('[data-section="agents"]') || document.body;
    const save = Array.from(section.querySelectorAll('button')).find((b) =>
      /^(Save|保存)$/i.test((b.textContent || '').trim()) && b.offsetParent !== null,
    );
    resolve({ ok: true, selected: selected(), saveDisabled: save ? save.disabled : null });
  }, 300));
})()""".replace("__BUSY_BUTTONS__", _BUSY_BUTTONS_JS)

# Scoped to the active agents section and to visible buttons: SettingsLayout keeps visited tabs mounted with ``hidden``.
_CLICK_SAVE_JS = """(() => {
  const section = document.querySelector('[data-section="agents"]') || document.body;
  const bodyLength = (document.body?.innerText || '').length;
  const save = Array.from(section.querySelectorAll('button')).find((btn) =>
    /^(Save|保存)$/i.test((btn.textContent || '').trim()) && btn.offsetParent !== null && !btn.disabled,
  );
  if (!save) return { ready: false, reason: 'no-enabled-visible-save-button', bodyLength };
  save.click();
  return { ready: true, bodyLength };
})()"""

# A finished save re-disables the Save button and drops its spinner.
_SAVE_COMPLETE_JS = """(() => {
  const section = document.querySelector('[data-section="agents"]') || document.body;
  const bodyLength = (document.body?.innerText || '').length;
  const save = Array.from(section.querySelectorAll('button')).find((btn) =>
    /^(Save|保存)$/i.test((btn.textContent || '').trim()) && btn.offsetParent !== null,
  );
  if (!save) return { ready: false, reason: 'no-visible-save-button', bodyLength };
  return { ready: save.disabled && !save.querySelector('.animate-spin'), bodyLength };
})()"""

# Records the PUT bodies the editor sends, so a failure tells "the page never sent it" from "the server did not keep it".
_INSTALL_FETCH_TAP_JS = """(() => {
  if (window.__busy_put_tap__) return { ok: true };
  window.__busy_put_bodies__ = [];
  const original = window.fetch.bind(window);
  window.fetch = (...args) => {
    const [url, options] = args;
    if (/\\/api\\/v1\\/user-agents\\/[^/]+$/.test(String(url)) && options?.method === 'PUT') {
      window.__busy_put_bodies__.push(options.body ? String(options.body) : null);
    }
    return original(...args);
  };
  window.__busy_put_tap__ = true;
  return { ok: true };
})()"""

_PUT_BODIES_JS = "(() => window.__busy_put_bodies__ ?? [])()"


def _as_dict(value: object, what: str) -> dict[str, object]:
    assert isinstance(value, dict), f"{what} is not an object: {value!r}"
    return value


def _create_agent(api_url: str, **fields: object) -> str:
    created = _as_dict(
        _as_dict(http_json("POST", f"{api_url}/api/v1/user-agents", dict(fields)), "create response").get("data"),
        "created agent",
    )
    agent_id = created.get("id") or created.get("agent_id")
    assert isinstance(agent_id, str) and agent_id, json.dumps(created, ensure_ascii=False)
    return agent_id


def _agent(api_url: str, agent_id: str) -> dict[str, object]:
    fetched = _as_dict(http_json("GET", f"{api_url}/api/v1/user-agents/{agent_id}"), "get response")
    return _as_dict(fetched.get("data"), "agent")


def _stored_mode(api_url: str, agent_id: str) -> object:
    return _agent(api_url, agent_id).get("busy_input_mode")


def _update(api_url: str, agent_id: str, fields: dict[str, object]) -> dict[str, object]:
    updated = _as_dict(http_json("PUT", f"{api_url}/api/v1/user-agents/{agent_id}", fields), "update response")
    return _as_dict(updated.get("data"), "updated agent")


def _wait_stored_mode(api_url: str, agent_id: str, expected: str, *, put_bodies: list[object]) -> None:
    deadline = time.monotonic() + 30.0
    last: object = None
    while time.monotonic() < deadline:
        last = _stored_mode(api_url, agent_id)
        if last == expected:
            return
        time.sleep(1.0)
    raise AssertionError(
        f"busy_input_mode did not persist: expected={expected!r} stored={last!r}\nPUT bodies the page sent: {json.dumps(put_bodies, ensure_ascii=False)}"
    )


def _behavior(state: dict[str, object]) -> str | None:
    index = state.get("selected")
    return _BUTTON_ORDER[index] if isinstance(index, int) and 0 <= index < len(_BUTTON_ORDER) else None


def _choose_js(behavior: str) -> str:
    return _CHOOSE_JS.replace("__INDEX__", str(_BUTTON_ORDER.index(behavior)))


def _probe_editor(client: ChromeMcpClient, page: McpPage) -> dict[str, object]:
    probe = wait_for_state(client, page, _PROBE_JS, timeout_sec=_warm_ui_parallel_wait_sec(60.0))
    assert probe.get("ready") is True, json.dumps(probe, indent=2, ensure_ascii=False)
    return probe


def _save_editor(client: ChromeMcpClient, page: McpPage) -> list[object]:
    """Clicks the enabled Save button, waits for the editor to settle and returns the PUT bodies the page sent."""
    clicked = wait_for_state(client, page, _CLICK_SAVE_JS, timeout_sec=_warm_ui_parallel_wait_sec(20.0))
    assert clicked.get("ready") is True, clicked
    saved = wait_for_state(client, page, _SAVE_COMPLETE_JS, timeout_sec=_warm_ui_parallel_wait_sec(30.0))
    assert saved.get("ready") is True, json.dumps(saved, indent=2, ensure_ascii=False)
    bodies = client.evaluate(page, _PUT_BODIES_JS, timeout_sec=15.0)
    assert isinstance(bodies, list), bodies
    return bodies


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="STANDARD",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_agent_busy_input_mode_edit_persists_via_ui() -> None:
    """Queue chosen in the Capabilities tab must be stored by the server and shown again after a reload."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)

    agent_id = _create_agent(api_url, name=f"busy-e2e-{uuid.uuid4().hex[:8]}")
    try:
        assert _stored_mode(api_url, agent_id) is None, "a fresh agent must store no Busy Input Behavior"

        warm_ui_route("/settings")
        edit_path = f"{_EDIT_PATH}{agent_id}"
        with open_settings_subroute(edit_path, timeout_ms=120_000) as (client, page):
            client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
            dismiss_blocking_modals(client, page)

            # T1: the editor offers the default behavior, selected.
            probe = _probe_editor(client, page)
            assert _behavior(probe) == "redirect", f"a fresh agent must show Redirect selected: {probe}"

            # T2: choosing Queue marks the editor dirty, so Save unlocks.
            client.evaluate(page, _INSTALL_FETCH_TAP_JS, timeout_sec=15.0)
            chosen = _as_dict(client.evaluate(page, _choose_js("queue"), timeout_sec=15.0), "choose result")
            assert chosen.get("ok") is True and _behavior(chosen) == "queue", chosen
            assert chosen.get("saveDisabled") is False, f"choosing Queue must unlock Save: {chosen}"
            put_bodies = _save_editor(client, page)

            # T3: the server keeps what the page sent.
            _wait_stored_mode(api_url, agent_id, "queue", put_bodies=put_bodies)

            # T4: a reloaded editor reads Queue back from the server.
            reload_mcp_page(client, page, target_url=f"{get_e2e_ui_url().rstrip('/')}{edit_path}", timeout_ms=90_000)
            dismiss_blocking_modals(client, page)
            reloaded = _probe_editor(client, page)
            assert _behavior(reloaded) == "queue", f"the reloaded editor must show the stored Queue: {reloaded}"
    finally:
        http_json("DELETE", f"{api_url}/api/v1/user-agents/{agent_id}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="STANDARD",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_agent_busy_input_mode_survives_update_clone_and_clear() -> None:
    """A saved mode is kept by create, a partial update and a clone; a refused value stores nothing; null clears it."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    name = f"busy-api-{uuid.uuid4().hex[:8]}"
    agent_id = _create_agent(api_url, name=name, busy_input_mode="steer")
    clone_id: str | None = None
    try:
        # A1: create stores the mode, and an update that leaves it out keeps it.
        assert _stored_mode(api_url, agent_id) == "steer", "create must store the mode it was given"
        edited = _update(api_url, agent_id, {"description": "edited"})
        assert edited.get("busy_input_mode") == "steer", f"an update that omits the mode must keep it: {edited}"
        assert _agent(api_url, agent_id).get("description") == "edited"

        # A2: a mode the composer cannot act on is refused, and the stored one stays.
        status, refused = http_json_once("PUT", f"{api_url}/api/v1/user-agents/{agent_id}", {"busy_input_mode": "bogus"})
        assert status == 422, f"an unknown mode must be refused, got {status}: {refused}"
        assert _stored_mode(api_url, agent_id) == "steer", "a refused value must store nothing"

        # A3: a clone carries the mode, and every mode reads back after it is saved.
        cloned = _as_dict(
            _as_dict(
                http_json("POST", f"{api_url}/api/v1/user-agents/{agent_id}/clone", {"name": f"{name}-clone"}), "clone response"
            ).get("data"),
            "cloned agent",
        )
        cloned_id = cloned.get("id")
        assert isinstance(cloned_id, str) and cloned_id, json.dumps(cloned, ensure_ascii=False)
        clone_id = cloned_id
        assert _stored_mode(api_url, clone_id) == "steer", "a clone must carry the mode over"
        for mode in ("queue", "redirect", "steer"):
            assert _update(api_url, agent_id, {"busy_input_mode": mode}).get("busy_input_mode") == mode
            assert _stored_mode(api_url, agent_id) == mode, f"{mode} must read back after it was saved"

        # A4: an explicit null clears the mode, and the clone keeps its own.
        assert _update(api_url, agent_id, {"busy_input_mode": None}).get("busy_input_mode") is None
        assert _stored_mode(api_url, agent_id) is None, "an explicit null must clear the mode"
        assert _stored_mode(api_url, clone_id) == "steer", "clearing the original must not touch its clone"
    finally:
        if clone_id is not None:
            http_json("DELETE", f"{api_url}/api/v1/user-agents/{clone_id}")
        http_json("DELETE", f"{api_url}/api/v1/user-agents/{agent_id}")
