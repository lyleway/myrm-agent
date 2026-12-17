"""Chrome helpers shared by the nodes that work in the Manage Plugins dialog: seed an imported plugin, open the dialog.

[INPUT]
- tests.support.chrome_mcp_e2e::(get_e2e_api_url, http_json, wait_for_state, dismiss_blocking_modals) (POS: owned Chrome page, effect-guarded API calls, state polling)

[OUTPUT]
- seed_plugin_mcp_servers: persists the MCP servers of an imported plugin through the real config API and waits until the backend lists the plugin
- open_plugin_manager: Settings > Skills with the Manage Plugins button pressed, for the caller to wait for what it needs inside the dialog

[POS]
An imported plugin leaves nothing but its MCP server rows (``extra_params.plugin_name``), so writing those rows through the config API is
the plugin as the backend sees it. The dialog is then reached the way a user reaches it: the Installed tab, then the Manage Plugins button.
"""

from __future__ import annotations

import time
from collections.abc import Mapping

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    dismiss_blocking_modals,
    get_e2e_api_url,
    http_json,
    wait_for_state,
)

# Radix TabsTrigger switches on onMouseDown (button 0), not onClick — a plain
# .click() never changes the tab. Dispatch the full pointer/mouse sequence a real
# user produces so context.onValueChange fires. Matches all locales of the tab.
_CLICK_TAB_JS = """() => {
  const tab = Array.from(document.querySelectorAll('[role="tab"]')).find((t) => {
    const text = (t.textContent || '').trim();
    return /^(Installed|已安装)(\\d*)$/.test(text);
  });
  if (!tab) return { ok: false, err: 'installed-tab-not-found' };
  const opts = {
    bubbles: true,
    cancelable: true,
    composed: true,
    button: 0,
    ctrlKey: false,
    detail: 1,
    view: window,
  };
  tab.dispatchEvent(new PointerEvent('pointerdown', { ...opts, pointerId: 1, isPrimary: true }));
  tab.dispatchEvent(new MouseEvent('mousedown', opts));
  tab.dispatchEvent(new PointerEvent('pointerup', { ...opts, pointerId: 1, isPrimary: true }));
  tab.dispatchEvent(new MouseEvent('mouseup', opts));
  tab.dispatchEvent(new MouseEvent('click', opts));
  return { ok: true };
}"""

_INSTALLED_TAB_READY_JS = """(() => {
  const btn = Array.from(document.querySelectorAll('[role="tab"]')).find((el) => {
    const text = (el.textContent || '').trim();
    return /^(Installed|已安装)(\\d*)$/.test(text);
  });
  return { ready: !!btn, err: 'installed-tab-not-found' };
})()"""

# The Manage Plugins button renders only on the "Installed" subtab (default
# subtab on non-sandbox deployments is "Discover"), so switch tabs first.
_MANAGER_AVAILABLE_JS = """(() => {
  const btn = Array.from(document.querySelectorAll('button[title]')).find(
    (el) => /Manage Plugins|管理插件|插件管理/.test(el.getAttribute('title') || ''),
  );
  return { ready: !!btn, err: 'manager-button-not-found' };
})()"""

_OPEN_MANAGER_JS = """(() => {
  const btn = Array.from(document.querySelectorAll('button[title]')).find(
    (el) => /Manage Plugins|管理插件|插件管理/.test(el.getAttribute('title') || ''),
  );
  if (!btn) return { ok: false, err: 'manager-button-not-found' };
  btn.click();
  return { ok: true };
})()"""

_SEED_WAIT_SEC = 30.0


def seed_plugin_mcp_servers(plugin_name: str, servers: Mapping[str, bool]) -> None:
    """Persist an imported plugin's MCP servers (name to enabled) through the real config API.

    Replaces every MCP server of the runtime, which is why the nodes using it declare a global write.
    """
    api_url = get_e2e_api_url()
    record = http_json("GET", f"{api_url}/api/v1/config/mcpServers")
    assert isinstance(record, dict)
    version = str(record.get("version") or "0")
    payload: dict[str, object] = {
        "deviceId": "web",
        "expectedVersion": version,
        "value": {
            "mcpConfigs": [
                {
                    "name": name,
                    "type": "stdio",
                    "command": "echo",
                    "args": ["pass"],
                    "description": f"E2E {'enabled' if enabled else 'disabled'} probe",
                    "enabled": enabled,
                    "extra_params": {"plugin_name": plugin_name},
                }
                for name, enabled in servers.items()
            ]
        },
    }
    http_json("PUT", f"{api_url}/api/v1/config/mcpServers", payload)

    deadline = time.monotonic() + _SEED_WAIT_SEC
    while time.monotonic() < deadline:
        installed = http_json("GET", f"{api_url}/api/v1/plugins/import/installed")
        assert isinstance(installed, list)
        plugin = next((p for p in installed if p.get("name") == plugin_name), None)
        if plugin and {s["name"] for s in plugin.get("server_meta", [])} == set(servers):
            return
        time.sleep(0.5)
    raise AssertionError(f"failed to seed plugin {plugin_name!r} mcp servers via installed API")


def open_plugin_manager(client: ChromeMcpClient, page: McpPage) -> None:
    """Switch to the Installed tab and press Manage Plugins on a Settings > Skills page."""
    dismiss_blocking_modals(client, page)

    tab_ready = wait_for_state(client, page, _INSTALLED_TAB_READY_JS, timeout_sec=90.0)
    assert tab_ready.get("ready") is True, tab_ready

    clicked = client.evaluate(page, f"({_CLICK_TAB_JS})()", timeout_sec=20.0)
    assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked

    manager_ready = wait_for_state(client, page, _MANAGER_AVAILABLE_JS, timeout_sec=60.0)
    assert manager_ready.get("ready") is True, manager_ready

    opened = client.evaluate(page, _OPEN_MANAGER_JS, timeout_sec=20.0)
    assert isinstance(opened, dict) and opened.get("ok") is True, opened
