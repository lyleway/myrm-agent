"""Chrome E2E: Plugin Manager dialog shows MCP server enabled/disabled badges.

Real user flow on /settings/skills (Skills tab): open the "Manage Plugins"
dialog and verify each imported MCP server renders its persisted ``enabled``
state (green dot + "Active" vs amber dot + "Disabled" + hint tooltip).

The backend /api/v1/plugins/import/installed endpoint is exercised over the real
backend (no LLM, no zip upload): the mcpServers row is seeded directly through
the real ConfigService API so the dialog displays real persisted state.
"""

from __future__ import annotations

import pytest

from tests.support.chrome_mcp_e2e import (
    get_e2e_api_url,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_plugin_manager import open_plugin_manager, seed_plugin_mcp_servers

_PLUGIN_NAME = "e2e-plugin"
_ENABLED_SERVER = "e2e-enabled-srv"
_DISABLED_SERVER = "e2e-disabled-srv"

_DIALOG_READY_JS = """(() => {
  const dialog = Array.from(document.querySelectorAll('[role="dialog"]')).find((node) => {
    const text = node.textContent || '';
    return /Manage Plugins|管理插件|插件管理/.test(text);
  });
  if (!dialog) return { ready: false, err: 'manager-dialog-not-found', text: (document.body?.innerText || '').slice(0, 1200) };
  const text = dialog.textContent || '';
  return {
    ready: /e2e-plugin/.test(text),
    hasEnabled: text.includes('e2e-enabled-srv') && /Active|已启用/.test(text),
    hasDisabled: text.includes('e2e-disabled-srv') && /Disabled|已禁用|未启用/.test(text),
    dialogText: text.slice(0, 1500),
  };
})()"""

_DIALOG_SERVER_BADGES_JS = """(() => {
  const dialog = Array.from(document.querySelectorAll('[role="dialog"]')).find((node) => {
    const text = node.textContent || '';
    return /Manage Plugins|管理插件|插件管理/.test(text);
  });
  if (!dialog) return { ready: false, err: 'manager-dialog-not-found' };
  const text = dialog.textContent || '';
  const enabledDot = dialog.querySelector('.bg-emerald-500');
  const disabledDot = dialog.querySelector('.bg-amber-500');
  const hint = dialog.querySelector('.cursor-help');
  return {
    ready: true,
    hasEnabledDot: !!enabledDot,
    hasDisabledDot: !!disabledDot,
    hasHintTooltip: !!hint,
    hintTitle: hint ? (hint.getAttribute('title') || '') : '',
    text: text.slice(0, 1500),
  };
})()"""


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_plugin_manager_shows_mcp_server_enabled_badges() -> None:
    """Real user flow: Manage Plugins dialog reflects persisted enabled state."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_plugin_mcp_servers(_PLUGIN_NAME, {_ENABLED_SERVER: True, _DISABLED_SERVER: False})

    warm_ui_route("/settings/skills")
    with open_settings_subroute("/settings/skills", timeout_ms=120_000) as (
        client,
        page,
    ):
        open_plugin_manager(client, page)

        dialog = wait_for_state(client, page, _DIALOG_READY_JS, timeout_sec=60.0)
        assert dialog.get("ready") is True, dialog
        assert dialog.get("hasEnabled") is True, dialog
        assert dialog.get("hasDisabled") is True, dialog

        badges = client.evaluate(page, _DIALOG_SERVER_BADGES_JS, timeout_sec=20.0)
        assert isinstance(badges, dict) and badges.get("ready") is True, badges
        assert badges.get("hasEnabledDot") is True, badges
        assert badges.get("hasDisabledDot") is True, badges
        assert badges.get("hasHintTooltip") is True, badges
        assert "MCP Settings" in badges.get("hintTitle", "") or "MCP 设置" in badges.get("hintTitle", ""), badges
        print(f"[plugin-manager-e2e] badge hint tooltip: {badges.get('hintTitle')}")
