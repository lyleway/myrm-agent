"""A chat seeded with workspace files, and the page steps the workspace-file Chrome E2E files share.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: Chrome MCP CDP test infrastructure: page driver, state waits, HTTP helper)

[OUTPUT]
- SeededChat: the id, agent, workspace folder and page url of a seeded chat
- seed_chat_with_files: a chat whose workspace holds the rich-media fixture files and the files given
- open_chat_page: the seeded chat opened in a page whose chat bridge is bound to it
- type_into_js: the script that types a text into a React-controlled input the way a keyboard does
- LOCALES: the languages the page ships
- locale_label: the text of one UI string in one shipped language, for asserting what the page says in the language it speaks
- locale_labels: the text of one UI string in every shipped language, for finding a control or a toast by what the user reads

[POS]
Seeding and page binding for the scenarios that read a chat's workspace through the page (the ``@`` popover, the Files tab).
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    ensure_desktop_viewport,
    http_json,
    open_mcp_page,
    wait_for_react_e2e_bridge,
    warm_ui_route,
)

_WAIT_BASE_SEC = 90.0
_LOCALES_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "locales"
LOCALES = ("en", "zh")


@cache
def _messages(locale: str) -> dict[str, object]:
    messages = json.loads((_LOCALES_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    assert isinstance(messages, dict), f"{locale}.json is not a message table"
    return messages


def _message(locale: str, namespace: str, key: str) -> str:
    node: object = _messages(locale)
    for part in (namespace, *key.split(".")):
        assert isinstance(node, dict), f"{namespace}.{key} is not a message of {locale}.json"
        node = node[part]
    assert isinstance(node, str), f"{namespace}.{key} is not a message of {locale}.json"
    return node


def locale_label(locale: str, namespace: str, key: str, **values: object) -> str:
    """The text at ``<namespace>.<key>`` (``key`` may be a dotted path) in ``locale``, ``{name}`` filled from ``values``."""
    text = _message(locale, namespace, key)
    for name, value in values.items():
        text = text.replace(f"{{{name}}}", str(value))
    return text


def locale_labels(namespace: str, key: str, **values: object) -> list[str]:
    """``locale_label`` in every shipped language, without duplicates: the page shows the one language it speaks."""
    return list(dict.fromkeys(locale_label(locale, namespace, key, **values) for locale in LOCALES))


@dataclass(frozen=True)
class SeededChat:
    chat_id: str
    agent_id: str
    workspace: Path
    url: str


def seed_chat_with_files(api_url: str, ui_url: str, files: Mapping[str, str]) -> SeededChat:
    """A chat whose workspace holds the rich-media fixture files and ``files`` (relative path to text)."""
    seeded = http_json("POST", f"{api_url}/api/v1/chats/test/seed-rich-media-preview-fixture")
    assert isinstance(seeded, dict), seeded
    chat_id = str(seeded.get("chat_id") or "")
    assert chat_id.startswith("e2ermd"), seeded
    workspace = Path(str(seeded.get("workspace_dir") or ""))
    assert workspace.is_dir(), seeded
    for relative, text in files.items():
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return SeededChat(
        chat_id=chat_id,
        agent_id=str(seeded.get("agent_id") or ""),
        workspace=workspace,
        url=f"{ui_url.rstrip('/')}/{chat_id}",
    )


def _attach_chat_js(chat_id: str) -> str:
    """Attach the page to the seeded chat and wait until the store knows it (the workspace is asked for per chat)."""
    chat_id_json = json.dumps(chat_id)
    return f"""(async () => {{
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.attachToChat) return {{ ok: false, err: 'no-bridge' }};
  await bridge.attachToChat({chat_id_json});
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {{
    if (window.__myrmChatStore?.getState?.().chatId === {chat_id_json}) return {{ ok: true }};
    await new Promise((resolve) => setTimeout(resolve, 250));
  }}
  return {{ ok: false, err: 'chat-not-bound' }};
}})()"""


@contextmanager
def open_chat_page(chat: SeededChat) -> Iterator[tuple[ChromeMcpClient, McpPage]]:
    """The seeded chat opened on a desktop viewport, with the page's chat bridge bound to it."""
    warm_ui_route("/")
    warm_ui_route(f"/{chat.chat_id}")
    wait_sec = _warm_ui_parallel_wait_sec(_WAIT_BASE_SEC)
    with open_mcp_page(chat.url, timeout_ms=120_000) as (client, page):
        ensure_desktop_viewport(client, page)
        dismiss_blocking_modals(client, page)
        bridge = wait_for_react_e2e_bridge(client, page, timeout_sec=wait_sec, page_url=chat.url)
        assert bridge.get("ready") is True, json.dumps(bridge, ensure_ascii=False)
        attached = client.evaluate(page, _attach_chat_js(chat.chat_id), timeout_sec=wait_sec)
        assert isinstance(attached, dict) and attached.get("ok") is True, attached
        dismiss_blocking_modals(client, page)
        yield client, page


def type_into_js(selector: str, text: str) -> str:
    """Type ``text`` into the input matching ``selector``: React reads the value its setter wrote, then the events."""
    return f"""(() => {{
  const el = document.querySelector({json.dumps(selector)});
  if (!el) return {{ ok: false, err: 'input-not-found' }};
  el.focus();
  const proto = el instanceof HTMLTextAreaElement
    ? window.HTMLTextAreaElement.prototype
    : window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  if (!setter) return {{ ok: false, err: 'setter-not-found' }};
  setter.call(el, {json.dumps(text)});
  el.setSelectionRange({len(text)}, {len(text)});
  el.dispatchEvent(new Event('input', {{ bubbles: true }}));
  el.dispatchEvent(new Event('change', {{ bubbles: true }}));
  return {{ ok: true, value: el.value }};
}})()"""
