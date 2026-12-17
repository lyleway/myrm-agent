"""Page scripts and API probes of the Chrome E2E tests that delete chats through the WebUI.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: shared real-Chrome page helpers and effect-guarded HTTP access to the E2E backend)

[OUTPUT]
- SeededChat, create_chat(), leave_context(), seed_chat_with_context(): a conversation that has left pins and a snapshot bookmark
- read_context(), assert_context_held(), assert_context_gone(): what the context root holds for a chat id, read through the API
- trashed_ids(), titled_in_trash(), chat_is_gone(), discard_chat(): trash membership, a trashed chat's title and cleanup through the API
- open_chat_list_page(): the sidebar page the tests start from
- soft_delete_from_sidebar(), open_trash_panel(), act_on_trashed_chat(), empty_trash_from_panel(): what a user clicks
- row_is_listed(): wait until the sidebar lists, or no longer lists, a chat

[POS]
Shared by the chat trash Chrome E2E tests. The context a chat leaves behind lives in the backend's context root, which
the test process cannot reach; the pins and bookmark routes read and write that very directory, so a chat id that is
recreated after its deletion and comes back empty proves the old directory is gone. Every click goes through the
rendered sidebar row menu, the trash panel and their confirm dialogs, matched by their English or Chinese labels.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    dismiss_blocking_modals,
    get_e2e_ui_url,
    http_json,
    http_json_once,
    open_mcp_page,
    wait_for_react_e2e_bridge,
    wait_for_state,
    warm_ui_route,
)

SNAPSHOT_NAME = "1700000000_ab12cd34.jsonl.gz"
TRASH_PAGE_SIZE = 100

DELETE_DIALOG = "Delete Conversation|删除会话"
DELETE_CONFIRM = "Delete|删除"
FOREVER = "Delete Forever|永久删除"
RESTORE = "Restore|恢复"
EMPTY_TRASH = "Empty Trash|清空回收站"

_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""

_PRELUDE = """const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const label = (el) => (el.textContent || '').trim();
const press = (el) => {
  el.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, pointerId: 1, pointerType: 'mouse', button: 0 }));
  el.click();
};
const exact = (source) => new RegExp('^(' + source + ')$');
const alertFor = (titleSource, needle) => Array.from(document.querySelectorAll('[role="alertdialog"]'))
  .find((dialog) => new RegExp(titleSource).test(dialog.textContent || '') && (dialog.textContent || '').includes(needle));
const trashPanel = () => Array.from(document.querySelectorAll('[role="dialog"]'))
  .find((dialog) => {
    const heading = dialog.querySelector('h1, h2, h3');
    return !!heading && /^(Trash|回收站)$/.test(label(heading));
  });
const cardsFor = (panel, title) => Array.from(panel.querySelectorAll('p'))
  .filter((el) => label(el) === title)
  .map((heading) => heading.closest('div.group'))
  .filter((card) => card !== null);
const rowFor = (chatId) => {
  const anchors = Array.from(document.querySelectorAll('a[href=' + JSON.stringify('/' + chatId) + ']'));
  return anchors.find((anchor) => anchor.querySelector('button')) || anchors[0] || null;
};"""

_SOFT_DELETE_OPEN = """const existing = alertFor(__DIALOG__, '');
if (existing) return { ready: true, reason: 'dialog-already-open' };
const row = rowFor(__CHAT_ID__);
if (!row) {
  return { ready: false, reason: 'no-row', hrefs: Array.from(document.querySelectorAll('aside a[href]')).slice(0, 6).map((a) => a.getAttribute('href')) };
}
const deleteItem = () => Array.from(document.querySelectorAll('[role="menuitem"]')).find((el) => exact('Delete|删除').test(label(el)));
if (!deleteItem()) {
  const more = Array.from(row.querySelectorAll('button')).find((b) => exact('More|更多').test(b.getAttribute('aria-label') || ''));
  if (!more) return { ready: false, reason: 'no-more-button' };
  press(more);
  await sleep(400);
}
const item = deleteItem();
if (!item) {
  return { ready: false, reason: 'no-delete-item', items: Array.from(document.querySelectorAll('[role="menuitem"]')).map(label) };
}
item.click();
await sleep(300);
return { ready: !!alertFor(__DIALOG__, ''), reason: 'clicked-delete' };"""

_CONFIRM = """const dialog = alertFor(__DIALOG__, __NEEDLE__);
if (!dialog) return { ready: false, reason: 'no-dialog' };
const button = Array.from(dialog.querySelectorAll('button')).find((b) => exact(__CONFIRM__).test(label(b)) && !b.disabled);
if (!button) return { ready: false, reason: 'no-confirm', buttons: Array.from(dialog.querySelectorAll('button')).map(label) };
button.click();
return { ready: true };"""

_ROW_STATE = """const present = !!rowFor(__CHAT_ID__);
return { ready: present === __WANT_PRESENT__, present, dialogOpen: !!document.querySelector('[role="alertdialog"]') };"""

_OPEN_TRASH = """if (trashPanel()) return { ready: true, reason: 'panel-already-open' };
const trigger = Array.from(document.querySelectorAll('button[aria-haspopup="dialog"]')).find((b) => /^(Trash|回收站)\\s*\\d*$/.test(label(b)));
if (!trigger) return { ready: false, reason: 'no-trash-button' };
trigger.click();
await sleep(600);
return { ready: !!trashPanel(), reason: 'clicked-trash-button' };"""

_TRASH_CARD_ACTION = """const panel = trashPanel();
if (!panel) return { ready: false, reason: 'no-panel' };
const card = cardsFor(panel, __TITLE__)[0];
if (!card) return { ready: false, reason: 'no-card', panel: label(panel).slice(0, 200) };
const button = Array.from(card.querySelectorAll('button')).find((b) => exact(__ACTION__).test(label(b)));
if (!button) return { ready: false, reason: 'no-button', buttons: Array.from(card.querySelectorAll('button')).map(label) };
button.click();
await sleep(300);
return { ready: true };"""

_TRASH_CARD_COUNT = """const panel = trashPanel();
if (!panel) return { ready: false, reason: 'no-panel' };
const count = cardsFor(panel, __TITLE__).length;
return { ready: count >= __AT_LEAST__ && count <= __AT_MOST__, count, panel: label(panel).slice(0, 160) };"""

_EMPTY_TRASH_BUTTON = """const panel = trashPanel();
if (!panel) return { ready: false, reason: 'no-panel' };
const button = Array.from(panel.querySelectorAll('button')).find((b) => /^(Empty Trash|清空回收站)\\s*\\(\\d+\\)$/.test(label(b)));
if (!button) return { ready: false, reason: 'no-empty-button', panel: label(panel).slice(0, 200) };
button.click();
await sleep(300);
return { ready: true };"""

_TRASH_IS_EMPTY = """const panel = trashPanel();
if (!panel) return { ready: false, reason: 'no-panel' };
return { ready: /Trash is empty|回收站为空/.test(label(panel)), panel: label(panel).slice(0, 160) };"""


def _script(body: str, **values: object) -> str:
    """An async page script: ``__NAME__`` tokens in ``body`` become the JSON of the keyword of that name."""
    source = f"(async () => {{\n{_PRELUDE}\n{body}\n}})()"
    for name, value in values.items():
        source = source.replace(f"__{name.upper()}__", json.dumps(value, ensure_ascii=False))
    return source


@dataclass(frozen=True)
class SeededChat:
    """A stored conversation together with the context it has left in the context root."""

    chat_id: str
    title: str
    pins: tuple[str, ...]
    bookmark_label: str


def _data(response: object) -> dict[str, object]:
    assert isinstance(response, dict), response
    data = response.get("data")
    assert isinstance(data, dict), response
    return data


def create_chat(api_url: str, label: str, *, stored_turn: bool) -> SeededChat:
    """Create a chat, with a stored question and answer unless the test runs the turn itself."""
    suffix = uuid.uuid4().hex[:10]
    chat = SeededChat(
        chat_id=f"e2etrash_{label}_{suffix}",
        title=f"E2E trash {label} {suffix}",
        pins=(f"notes/{label}_{suffix}.md",),
        bookmark_label=f"bookmark {label} {suffix}",
    )
    turn = [
        {"messageId": f"msg_u_{suffix}", "chatId": chat.chat_id, "role": "user", "content": f"Question {suffix}"},
        {"messageId": f"msg_a_{suffix}", "chatId": chat.chat_id, "role": "assistant", "content": f"Answer {suffix}"},
    ]
    http_json(
        "POST",
        f"{api_url}/api/v1/chats/",
        body={
            "chat_id": chat.chat_id,
            "title": chat.title,
            "action_mode": "agent",
            "is_incognito": False,
            "messages": turn if stored_turn else [],
        },
    )
    return chat


def leave_context(api_url: str, chat: SeededChat) -> None:
    """Give the chat what a session leaves in the context root: a pinned file and a snapshot bookmark."""
    http_json("PUT", f"{api_url}/api/v1/chats/{chat.chat_id}/context/pins", body={"files": list(chat.pins)})
    http_json(
        "POST",
        f"{api_url}/api/v1/chats/{chat.chat_id}/context/branches",
        body={"snapshot_path": f".context/{chat.chat_id}/snapshots/{SNAPSHOT_NAME}", "label": chat.bookmark_label},
    )
    assert_context_held(api_url, chat)


def seed_chat_with_context(api_url: str, label: str) -> SeededChat:
    """A stored two-message conversation that has left a pinned file and a snapshot bookmark."""
    chat = create_chat(api_url, label, stored_turn=True)
    leave_context(api_url, chat)
    return chat


def read_context(api_url: str, chat_id: str) -> tuple[list[str], list[str]]:
    """The chat's pinned files and its bookmark labels, as the backend reads them from the context root."""
    pins = _data(http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/context/pins")).get("files")
    branches = _data(http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/context/branches")).get("branches")
    assert isinstance(pins, list) and isinstance(branches, list)
    labels = [str(branch.get("label")) for branch in branches if isinstance(branch, dict)]
    return [str(pin) for pin in pins], labels


def assert_context_held(api_url: str, chat: SeededChat) -> None:
    assert read_context(api_url, chat.chat_id) == (list(chat.pins), [chat.bookmark_label]), chat.chat_id


def assert_context_gone(api_url: str, chat: SeededChat) -> None:
    """A chat that takes the deleted id starts with no pins and no bookmark: the old context directory is gone."""
    http_json("POST", f"{api_url}/api/v1/chats/", body={"chat_id": chat.chat_id, "title": f"{chat.title} again"})
    try:
        assert read_context(api_url, chat.chat_id) == ([], []), f"{chat.chat_id} kept its context after deletion"
    finally:
        discard_chat(api_url, chat.chat_id)


def _trash_items(api_url: str) -> list[dict[str, object]]:
    items = _data(http_json("GET", f"{api_url}/api/v1/chats/trash?page=1&page_size={TRASH_PAGE_SIZE}")).get("items")
    assert isinstance(items, list)
    return [item for item in items if isinstance(item, dict)]


def trashed_ids(api_url: str) -> set[str]:
    return {str(item.get("id")) for item in _trash_items(api_url)}


def titled_in_trash(api_url: str, chat: SeededChat, *, timeout_sec: float) -> SeededChat:
    """The chat with the title its trash entry holds, as its trash card shows it.

    The page retitles an open chat a moment after a real turn's reply and a trashed chat takes no further title, so
    only a title read once the chat is in the trash is the one its card shows. A title made of the first words of a
    long request can end in a space, which the card's text does not keep.
    """
    deadline = time.monotonic() + timeout_sec
    while True:
        for item in _trash_items(api_url):
            if item.get("id") == chat.chat_id:
                return replace(chat, title=str(item.get("title")).strip())
        assert time.monotonic() < deadline, f"{chat.chat_id} is not in the trash {timeout_sec}s after its deletion"
        time.sleep(1.0)


def chat_is_gone(api_url: str, chat_id: str) -> bool:
    status, _ = http_json_once("GET", f"{api_url}/api/v1/chats/{chat_id}")
    return status == 404


def discard_chat(api_url: str, chat_id: str) -> None:
    """Remove a chat for good wherever it is; a chat that is already gone is fine."""
    http_json_once("DELETE", f"{api_url}/api/v1/chats/{chat_id}")
    http_json_once("DELETE", f"{api_url}/api/v1/chats/trash/{chat_id}")


@contextmanager
def open_chat_list_page() -> Iterator[tuple[ChromeMcpClient, McpPage, str]]:
    """The WebUI home page with its sidebar chat list, past the one-off dialogs."""
    page_url = f"{get_e2e_ui_url()}/"
    warm_ui_route("/")
    with open_mcp_page(page_url, request_timeout_sec=300.0) as (client, page):
        client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
        wait_for_react_e2e_bridge(client, page, timeout_sec=90.0, page_url=page_url)
        dismiss_blocking_modals(client, page)
        yield client, page, page_url


def _step(client: ChromeMcpClient, page: McpPage, page_url: str, source: str, *, timeout_sec: float = 45.0) -> dict[str, object]:
    state = wait_for_state(client, page, source, timeout_sec=timeout_sec, page_url=page_url)
    assert state.get("ready") is True, json.dumps(state, ensure_ascii=False)
    return state


def soft_delete_from_sidebar(client: ChromeMcpClient, page: McpPage, page_url: str, chat: SeededChat) -> None:
    """Row menu, Delete, confirm: the conversation leaves the list for the trash."""
    _step(client, page, page_url, _script(_SOFT_DELETE_OPEN, dialog=DELETE_DIALOG, chat_id=chat.chat_id))
    _step(client, page, page_url, _script(_CONFIRM, dialog=DELETE_DIALOG, needle="", confirm=DELETE_CONFIRM))
    _step(client, page, page_url, _script(_ROW_STATE, chat_id=chat.chat_id, want_present=False))


def row_is_listed(client: ChromeMcpClient, page: McpPage, page_url: str, chat: SeededChat, *, listed: bool) -> None:
    _step(client, page, page_url, _script(_ROW_STATE, chat_id=chat.chat_id, want_present=listed))


def open_trash_panel(client: ChromeMcpClient, page: McpPage, page_url: str) -> None:
    _step(client, page, page_url, _script(_OPEN_TRASH))


def _cards_titled(client: ChromeMcpClient, page: McpPage, page_url: str, title: str, *, at_least: int, at_most: int) -> int:
    """Wait until the panel lists between ``at_least`` and ``at_most`` cards with ``title``; returns how many it lists."""
    state = _step(client, page, page_url, _script(_TRASH_CARD_COUNT, title=title, at_least=at_least, at_most=at_most))
    count = state.get("count")
    assert isinstance(count, int), state
    return count


def act_on_trashed_chat(client: ChromeMcpClient, page: McpPage, page_url: str, chat: SeededChat, *, forever: bool) -> None:
    """Restore the trashed chat, or delete it forever and confirm the dialog that names it.

    A card carries its chat's title and nothing else, and chats can share a title. The panel lists the newest deletion
    first and the action takes the first card of the title, so it acts on the chat deleted last; the card is gone
    when one card fewer bears the title.
    """
    listed = _cards_titled(client, page, page_url, chat.title, at_least=1, at_most=TRASH_PAGE_SIZE)
    action = FOREVER if forever else RESTORE
    _step(client, page, page_url, _script(_TRASH_CARD_ACTION, title=chat.title, action=action))
    if forever:
        _step(client, page, page_url, _script(_CONFIRM, dialog=FOREVER, needle=chat.title, confirm=FOREVER))
    _cards_titled(client, page, page_url, chat.title, at_least=0, at_most=listed - 1)


def empty_trash_from_panel(client: ChromeMcpClient, page: McpPage, page_url: str) -> None:
    """The panel's Empty Trash button and its confirm dialog."""
    _step(client, page, page_url, _script(_EMPTY_TRASH_BUTTON))
    _step(client, page, page_url, _script(_CONFIRM, dialog=EMPTY_TRASH, needle="", confirm=EMPTY_TRASH))
    _step(client, page, page_url, _script(_TRASH_IS_EMPTY))
