"""Real Chrome MCP E2E for the permission choice a person makes when giving a board task to an external agent.

The READY column's inline form offers an external agent "ask first" (the default) or Full Autonomy. Full Autonomy is
reachable only through a confirmation dialog, so cancelling leaves the choice where it was, and what the person
confirmed is what the task is stored with and what its card shows. Each node drives the real form in the real browser
and then reads the task back through the API, so a form that shows one choice and saves another fails here.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    navigate_mcp_page,
    open_settings_subroute,
    wait_for_state,
)

_AGENT_NAME = "e2e-claude-form"
# `claude` is a command the server's catalog knows as a command-line agent, and the form offers the choice only for
# agents it can restrict. The agent is never started: the card is parked behind the approval gate.
_AGENT_ENTRY: dict[str, object] = {
    "name": _AGENT_NAME,
    "type": "cli",
    "command": "claude",
    "args": [],
    "enabled": True,
    "permissionMode": "safe",
}

_MODE_FIELD = "kanban-create-external-mode"


@contextmanager
def _board_with_external_agent() -> Iterator[tuple[str, str]]:
    """Store one external agent in Settings and create an empty board; undo both on the way out."""
    api_url = get_e2e_api_url()
    config_url = f"{api_url}/api/v1/config/externalAgents"
    previous = http_json("GET", config_url)
    previous_value = previous.get("value") if isinstance(previous, dict) else None
    http_json("PUT", config_url, {"deviceId": "web", "value": {"agents": [_AGENT_ENTRY]}})
    board_name = f"Permission Form Board {time.time_ns()}"
    board = http_json(
        "POST",
        f"{api_url}/api/v1/kanban/boards",
        {"name": board_name, "description": "formal Chrome MCP E2E"},
    )
    assert isinstance(board, dict)
    board_id = str(board.get("board_id") or board.get("id") or "")
    assert board_id
    try:
        yield board_id, board_name
    finally:
        http_json("DELETE", f"{api_url}/api/v1/kanban/boards/{board_id}")
        restored = previous_value if isinstance(previous_value, dict) and previous_value else {"agents": []}
        http_json("PUT", config_url, {"deviceId": "web", "value": restored})


def _open_board(client: ChromeMcpClient, page: McpPage, board_id: str, board_name: str) -> None:
    """Enter the board through its deep link, the most stable entry under a shared UI."""
    navigate_mcp_page(
        client,
        page,
        f"{get_e2e_ui_url().rstrip('/')}/settings/kanban?board_id={board_id}",
        timeout_ms=90_000,
    )
    state = wait_for_state(
        client,
        page,
        f"""(() => {{
          const view = document.querySelector('[data-testid="kanban-board-view"]');
          const text = view?.textContent || '';
          return {{ ready: !!view && text.includes({board_name!r}), text }};
        }})()""",
        timeout_sec=120.0,
        page_url="/settings/kanban",
        pin_direct_blank_heal=True,
    )
    assert board_name in str(state.get("text") or "")


def _click(client: ChromeMcpClient, page: McpPage, testid: str) -> bool:
    return bool(
        client.evaluate(
            page,
            f"""(() => {{
              const el = document.querySelector('[data-testid={json.dumps(testid)}]');
              if (!el) return false;
              el.click();
              return true;
            }})()""",
            timeout_sec=5.0,
        )
    )


def _set_select(client: ChromeMcpClient, page: McpPage, testid: str, value: str) -> bool:
    """Choose an option the way a person does: set the value, then fire the change React listens to."""
    return bool(
        client.evaluate(
            page,
            f"""(() => {{
              const el = document.querySelector('[data-testid={json.dumps(testid)}]');
              if (!el) return false;
              const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
              setter.call(el, {json.dumps(value)});
              el.dispatchEvent(new Event('change', {{ bubbles: true }}));
              return true;
            }})()""",
            timeout_sec=5.0,
        )
    )


def _set_input(client: ChromeMcpClient, page: McpPage, selector: str, value: str) -> bool:
    return bool(
        client.evaluate(
            page,
            f"""(() => {{
              const el = document.querySelector({json.dumps(selector)});
              if (!el) return false;
              const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
              setter.call(el, {json.dumps(value)});
              el.dispatchEvent(new Event('input', {{ bubbles: true }}));
              return true;
            }})()""",
            timeout_sec=5.0,
        )
    )


_FORM_STATE_JS = """(() => {
  const mode = document.querySelector('[data-testid="kanban-create-external-mode"]');
  const hint = document.querySelector('[data-testid="kanban-create-external-mode-hint"]');
  const dialog = document.querySelector('[role="alertdialog"]');
  return {
    mode: mode ? mode.value : null,
    hint: !!hint,
    dialog: dialog ? dialog.textContent : null,
  };
})()"""


def _form_state(client: ChromeMcpClient, page: McpPage) -> dict[str, object]:
    state = client.evaluate(page, _FORM_STATE_JS, timeout_sec=5.0)
    assert isinstance(state, dict)
    return state


def _open_form_for_external_agent(client: ChromeMcpClient, page: McpPage) -> None:
    """Open the READY column's inline form and hand the new task to the stored external agent."""
    wait_for_state(
        client,
        page,
        """(() => ({ ready: !!document.querySelector('[data-testid="kanban-add-task-ready"]') }))()""",
        timeout_sec=60.0,
    )
    assert _click(client, page, "kanban-add-task-ready")
    wait_for_state(
        client,
        page,
        """(() => ({
          ready: !!document.querySelector('[data-testid="kanban-create-submit"]')
            && !!document.querySelector('[data-testid="kanban-create-executor-select"]'),
        }))()""",
        timeout_sec=60.0,
    )
    assert _set_select(client, page, "kanban-create-executor-select", _AGENT_NAME)
    wait_for_state(
        client,
        page,
        f"""(() => ({{ ready: !!document.querySelector('[data-testid="{_MODE_FIELD}"]') }}))()""",
        timeout_sec=30.0,
    )


def _submit_parked_card(client: ChromeMcpClient, page: McpPage, title: str) -> None:
    """Fill the title, park the card behind the approval gate so no agent is started, and submit."""
    assert _set_input(client, page, 'input[placeholder="Task title"], input[placeholder="任务标题"]', title)
    assert _click(client, page, "kanban-create-require-approval")
    assert _click(client, page, "kanban-create-submit")


def _wait_for_stored_task(api_url: str, board_id: str, title: str) -> dict[str, object]:
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        listing = http_json("GET", f"{api_url}/api/v1/kanban/boards/{board_id}/tasks")
        items = listing.get("items") if isinstance(listing, dict) else None
        for task in items if isinstance(items, list) else []:
            if isinstance(task, dict) and task.get("title") == title:
                return task
        time.sleep(1.5)
    raise AssertionError(f"Task {title!r} was not stored on board {board_id}")


def _read_card_badges(client: ChromeMcpClient, page: McpPage, task_id: str) -> dict[str, object]:
    return wait_for_state(
        client,
        page,
        f"""(() => {{
          const card = document.getElementById({json.dumps(f"kanban-task-{task_id}")});
          return {{
            ready: !!card,
            agent: !!card?.querySelector('[data-testid="kanban-card-external-agent"]'),
            autonomous: !!card?.querySelector('[data-testid="kanban-card-external-autonomous"]'),
          }};
        }})()""",
        timeout_sec=60.0,
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(420)
def test_kanban_form_cancelled_full_autonomy_stays_ask_first() -> None:
    title = f"Ask-first card {time.time_ns()}"
    api_url = get_e2e_api_url()
    with _board_with_external_agent() as (board_id, board_name):
        with open_settings_subroute("/settings/kanban") as (client, page):
            _open_board(client, page, board_id, board_name)
            _open_form_for_external_agent(client, page)

            opened = _form_state(client, page)
            assert opened == {"mode": "safe", "hint": False, "dialog": None}, opened

            assert _set_select(client, page, _MODE_FIELD, "allow_all")
            asked = wait_for_state(
                client,
                page,
                """(() => {
                  const dialog = document.querySelector('[role="alertdialog"]');
                  const mode = document.querySelector('[data-testid="kanban-create-external-mode"]');
                  return { ready: !!dialog, dialog: dialog?.textContent || '', mode: mode?.value ?? null };
                })()""",
                timeout_sec=20.0,
            )
            assert _AGENT_NAME in str(asked.get("dialog")), asked
            # The value moves only on the person's confirmation, never while the question is open.
            assert asked.get("mode") == "safe", asked

            assert _click(client, page, "confirm-dialog-cancel")
            declined = wait_for_state(
                client,
                page,
                """(() => ({ ready: !document.querySelector('[role="alertdialog"]') }))()""",
                timeout_sec=20.0,
            )
            assert declined.get("ready") is True
            assert _form_state(client, page) == {"mode": "safe", "hint": False, "dialog": None}

            _submit_parked_card(client, page, title)
            task = _wait_for_stored_task(api_url, board_id, title)
            assert task.get("external_agent") == _AGENT_NAME, task
            assert task.get("external_permission_mode") == "safe", task

            badges = _read_card_badges(client, page, str(task.get("task_id") or task.get("id")))
            assert badges.get("agent") is True, badges
            assert badges.get("autonomous") is False, badges


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(420)
def test_kanban_form_confirmed_full_autonomy_is_stored_and_shown_on_the_card() -> None:
    title = f"Full-autonomy card {time.time_ns()}"
    api_url = get_e2e_api_url()
    with _board_with_external_agent() as (board_id, board_name):
        with open_settings_subroute("/settings/kanban") as (client, page):
            _open_board(client, page, board_id, board_name)
            _open_form_for_external_agent(client, page)

            assert _set_select(client, page, _MODE_FIELD, "allow_all")
            wait_for_state(
                client,
                page,
                """(() => ({ ready: !!document.querySelector('[data-testid="confirm-dialog-confirm"]') }))()""",
                timeout_sec=20.0,
            )
            assert _click(client, page, "confirm-dialog-confirm")
            confirmed = wait_for_state(
                client,
                page,
                """(() => {
                  const mode = document.querySelector('[data-testid="kanban-create-external-mode"]');
                  const hint = document.querySelector('[data-testid="kanban-create-external-mode-hint"]');
                  return {
                    ready: mode?.value === 'allow_all' && !!hint,
                    mode: mode?.value ?? null,
                    dialogOpen: !!document.querySelector('[role="alertdialog"]'),
                  };
                })()""",
                timeout_sec=20.0,
            )
            assert confirmed.get("mode") == "allow_all", confirmed

            _submit_parked_card(client, page, title)
            task = _wait_for_stored_task(api_url, board_id, title)
            assert task.get("external_agent") == _AGENT_NAME, task
            assert task.get("external_permission_mode") == "allow_all", task

            badges = _read_card_badges(client, page, str(task.get("task_id") or task.get("id")))
            assert badges.get("agent") is True, badges
            assert badges.get("autonomous") is True, badges
