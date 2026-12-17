"""Chrome helpers for the Built-in Tools dialog of the agent editor: a throwaway agent to open it on, and the dialog opened as a user opens it.

[INPUT]
- tests.support.chrome_mcp_e2e::(http_json, wait_for_agent_settings_editor, wait_for_state) (POS: effect-guarded API calls, editor readiness, state polling)

[OUTPUT]
- create_editable_agent / delete_agent: a throwaway agent through the real user-agents API
- open_builtin_tools_dialog: the editor's Capabilities tab, then the Built-in Tools card, until the dialog lists its cards

[POS]
Each card of the dialog is ``[data-testid="builtin-<tool id>"]``; the caller reads or toggles the card it tests.
"""

from __future__ import annotations

import uuid

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    http_json,
    wait_for_agent_settings_editor,
    wait_for_state,
)

_CLICK_CAPABILITIES_JS = """(() => {
  const capTab = document.querySelector('[data-testid="agent-tab-capabilities"]');
  if (capTab && capTab.getAttribute('aria-selected') !== 'true') {
    capTab.click();
  }
  return { clicked: true };
})()"""

_BUILTIN_CARD_READY_JS = """(() => ({
  ready: /Built-in Tools|内置工具/i.test(document.body?.innerText || ''),
}))()"""

_OPEN_BUILTIN_DIALOG_JS = """(() => {
  const builtinCard = document.querySelector('[data-testid="agent-config-card-builtin_tools"]') ||
    Array.from(document.querySelectorAll('button')).find((btn) =>
      /Built-in Tools|内置工具/i.test(btn.textContent || ''),
    );
  if (!builtinCard) {
    return { clicked: false };
  }
  builtinCard.click();
  return { clicked: true };
})()"""

_DIALOG_READY_JS = """(() => ({
  ready:
    !!document.querySelector('[role="dialog"]') &&
    !!document.querySelector('[data-testid^="builtin-"]'),
}))()"""


def create_editable_agent(api_url: str, name: str) -> str:
    """Create an agent with two built-in tools on and return its id."""
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        {
            "name": f"{name} {uuid.uuid4().hex[:8]}",
            "description": "Chrome E2E throwaway agent",
            "system_prompt": "You are a test agent.",
            "mcp_ids": [],
            "skill_ids": [],
            "enabled_builtin_tools": ["web_search", "memory"],
        },
    )
    assert isinstance(created, dict), created
    body = created.get("data")
    agent = body if isinstance(body, dict) else created
    agent_id = agent.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


def delete_agent(api_url: str, agent_id: str) -> None:
    """Best-effort cleanup: a failed delete must not hide the verdict of the node that ran."""
    try:
        http_json("DELETE", f"{api_url}/api/v1/user-agents/{agent_id}", expected_statuses=frozenset({200, 204}))
    except RuntimeError:
        pass


def open_builtin_tools_dialog(client: ChromeMcpClient, page: McpPage, *, page_url: str) -> None:
    """From the agent editor at ``page_url``, open the Built-in Tools dialog and wait until it lists its cards."""
    editor = wait_for_agent_settings_editor(client, page, page_url=page_url, timeout_sec=90.0)
    assert editor.get("ready") is True, editor
    client.evaluate(page, _CLICK_CAPABILITIES_JS, timeout_sec=10.0)
    wait_for_state(client, page, _BUILTIN_CARD_READY_JS, timeout_sec=30.0)
    opened = client.evaluate(page, _OPEN_BUILTIN_DIALOG_JS, timeout_sec=15.0)
    assert isinstance(opened, dict) and opened.get("clicked") is True, f"Built-in Tools card not found: {opened}"
    wait_for_state(client, page, _DIALOG_READY_JS, timeout_sec=30.0)
