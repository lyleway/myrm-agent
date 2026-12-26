"""Wiki reply probes for the Chrome E2E suites: the agent and chat a reply is made in, the reply the server stored, the draft its
save button stages, and the pages a test published.

Each probe reads what the page or the server holds; none of them stands in for the path it checks.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from urllib.parse import quote

import pytest

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, http_json, wait_for_state

UI_WAIT_SEC = 60.0

# Both locales of the page: the probes do not pin one.
SAVE_TO_WIKI_LABELS = ("Compound to Wiki (Pending Review)", "沉淀到 Wiki（待审核）")
STAGE_LABELS = ("Stage for Review", "提交审核")

# Clicks the newest reply's save button once it is rendered; `wait_for_state` keeps polling until then.
CLICK_BY_LABEL_JS = """((labels) => {
  const buttons = [...document.querySelectorAll('button[aria-label]')]
    .filter((b) => labels.includes(b.getAttribute('aria-label')));
  const button = buttons[buttons.length - 1];
  if (!button) return { ready: false };
  button.click();
  return { ready: true };
})"""

_STAGE_DIALOG_JS = """((labels) => {
  const dialog = document.querySelector('[role="dialog"]');
  const button = dialog ? [...dialog.querySelectorAll('button')].find((b) => labels.includes(b.textContent.trim())) : null;
  if (!button) return { ready: false };
  if (button.disabled) return { ready: false, disabled: true };
  button.click();
  return { ready: true };
})"""

# The save dialog closes once the server has answered: a failed save leaves it open, and the wait then fails.
_DIALOG_CLOSED_JS = """(() => ({ ready: document.querySelector('[role="dialog"]') === null }))()"""


def call(expression: str, argument: object) -> str:
    return f"({expression})({json.dumps(argument, ensure_ascii=False)})"


def as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict), value
    return value


def create_wiki_agent(api_url: str, name: str) -> str:
    """An agent with the wiki as its only builtin tool (the default profile mounts none of them) that runs no commands and reads
    no files.

    The shell and the file tools are mounted in every agent-mode chat, and a model that has not found the other pages through the
    wiki may reach for them. A command waits for the user's approval, so the turn would stop at an approval card with no reply to
    read; a file read would hand over a page straight from disk. Denying the permissions hands the model its refusal at once and
    the turn goes on.
    """
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        body={
            "name": name,
            "description": f"{name} live E2E agent",
            "enabled_builtin_tools": ["wiki"],
            "security_overrides": {"permissions": {"code_interpreter": "deny", "file_read": "deny"}},
        },
    )
    data = created.get("data") if isinstance(created, dict) else None
    assert isinstance(data, dict) and data.get("id"), f"the agent was not created: {created}"
    return str(data["id"])


def create_chat(api_url: str, chat_id: str, agent_id: str, title: str) -> None:
    """An empty agent-mode chat bound to the agent, so its turns run the agent path."""
    created = http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={"chat_id": chat_id, "title": title, "agent_id": agent_id, "action_mode": "agent", "messages": []},
    )
    assert isinstance(created, dict) and created.get("success") is True, f"the chat was not created: {created}"


def stored_assistant_message(api_url: str, chat_id: str) -> tuple[str, str]:
    """The id and text of the reply the server stored for the chat once it is there: what a reload of the chat shows."""
    deadline = time.monotonic() + UI_WAIT_SEC
    while time.monotonic() < deadline:
        stored = as_dict(http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/messages"))
        messages = as_dict(stored.get("data")).get("messages")
        assert isinstance(messages, list), stored
        replies = [as_dict(m) for m in messages if isinstance(m, dict) and m.get("role") == "assistant"]
        if replies:
            assert len(replies) == 1, f"the chat should hold one reply: {replies}"
            return str(replies[0]["messageId"]), str(replies[0]["content"])
        time.sleep(1.0)
    pytest.fail(f"the server stored no reply for chat {chat_id} within {UI_WAIT_SEC}s")


def staged_drafts(api_url: str, agent_id: str, message_id: str) -> list[tuple[int, str]]:
    """The pending drafts that record the message, as (edit id, proposed content); polled until one is there or the wait runs out."""
    deadline = time.monotonic() + UI_WAIT_SEC
    while True:
        pending = as_dict(http_json("GET", f"{api_url}/api/v1/wiki/pending?agent_id={agent_id}"))
        edits = pending.get("pending_edits")
        assert isinstance(edits, list), pending
        drafts: list[tuple[int, str]] = []
        for edit in edits:
            record = as_dict(edit)
            proposed = str(record.get("proposed_content") or "")
            edit_id = record.get("id")
            if message_id in proposed:
                assert isinstance(edit_id, int), record
                drafts.append((edit_id, proposed))
        if drafts or time.monotonic() >= deadline:
            return drafts
        time.sleep(1.0)


def save_reply_to_wiki(
    client: ChromeMcpClient, page: McpPage, api_url: str, agent_id: str, message_id: str
) -> list[tuple[int, str]]:
    """Press the reply's own save button and its confirm; returns the drafts the server holds for the reply once the dialog closes."""
    wait_for_state(client, page, call(CLICK_BY_LABEL_JS, list(SAVE_TO_WIKI_LABELS)), timeout_sec=UI_WAIT_SEC)
    wait_for_state(client, page, call(_STAGE_DIALOG_JS, list(STAGE_LABELS)), timeout_sec=UI_WAIT_SEC)
    wait_for_state(client, page, _DIALOG_CLOSED_JS, timeout_sec=UI_WAIT_SEC)
    return staged_drafts(api_url, agent_id, message_id)


def delete_wiki_concepts(api_url: str, agent_id: str, names: Iterable[str]) -> None:
    """Remove the pages a test published from the agent's vault: the vector index is one collection for the whole runtime, so a
    page left behind can be retrieved by the questions of the next test."""
    for name in names:
        deleted = as_dict(http_json("DELETE", f"{api_url}/api/v1/wiki/concepts/{quote(name)}?agent_id={agent_id}"))
        assert deleted.get("success") is True, f"{name} was not removed: {deleted}"
