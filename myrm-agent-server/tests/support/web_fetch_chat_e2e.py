"""Chrome LIVE E2E support: a real model reads pages through web_fetch_tool in the chat page, and what each turn left behind.

[INPUT]
- tests.support.chrome_chat_page_observe (POS: the page has stopped streaming)
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.chrome_skill_hooks_composer (POS: drive_chat_turn, agent_bound)
- tests.support.chrome_skill_hooks_live_e2e (POS: agent and chat setup)
- tests.support.chrome_skill_hooks_observe (POS: stored chat)
- tests.support.evicted_drawer_selectors (POS: unfolding the progress panel)

[OUTPUT]
- WebFetchChat: a new chat of an agent that holds web_fetch_tool (and, when given, a network blocklist of hosts it must
  never read); ``send`` puts one message through the real composer and returns the turn once its server run is stored and
  the page has settled; ``backend_log`` is what the private backend logged since the chat opened
- WebFetchTurn: the stored turn (reply, web_fetch steps, the tool of each step that holds a stored full copy, citation
  sources) and the page's own account of it (the store's row of the reply, the links the reply shows, whatever the node's
  ``inspect`` read off the open page)
- read_with_web_fetch(): the one-turn case of WebFetchChat; EXAMPLE_PAGE_PROMPT: the one-page, cited-answer request
- read_reply_row(): the page's account of the newest reply, read again (after a reload, for one)
- panel_text(): the words of the unfolded progress panel
- step_urls() / citation_chips(): the urls one stored step lists / the reply's links that are citation chips

[POS]
Shared by tests/e2e/test_web_fetch_live_turn_chrome_e2e.py and test_web_fetch_chat_ui_chrome_e2e.py. Each turn is sent
through the real composer; the stored turn is read through the product API, the page through its own store and DOM.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import wait_until_not_streaming
from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    wait_for_state,
)
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import new_agent_chat, setup_auto_approving_agent
from tests.support.chrome_skill_hooks_observe import backend_log_since, stored_messages
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once
from tests.support.evicted_drawer_selectors import EXPAND_PROGRESS_PANEL_JS

_SYSTEM_PROMPT = "You are a helpful assistant. Always use web_fetch_tool when asked to fetch a URL."

# One page and one cited answer: the turn most nodes start from.
EXAMPLE_PAGE_PROMPT = (
    "请务必调用 web_fetch_tool 读取 https://example.com/ 的页面标题与正文，"
    "并用中文一句话总结页面内容（回复中请保留原文标题 Example Domain），句末用【编号】标注来源。"
)
_STORED_TURN_TIMEOUT_SEC = 300.0
_PAGE_SETTLE_TIMEOUT_SEC = 90.0
_FINISHED_STATUSES = ("complete", "error", "cancelled")

# The row the page's store holds for the newest reply, with the links its rendered reply shows. The reply's own element is
# the one that carries the message id without being the progress toggle (which carries it too). A reloaded page has no
# test bridge to ask whether it streams, so only a reply the bridge reports as streaming is not ready.
_REPLY_ROW_JS = """(() => {
  const state = window.__myrmChatStore?.getState?.();
  const assistants = (state?.messages ?? []).filter((row) => row.role === 'assistant');
  const assistant = assistants[assistants.length - 1];
  const streaming = window.__MYRM_E2E_CHAT__?.turnSnapshot?.().isStreaming ?? null;
  if (!assistant) return { ready: false, reason: 'no-assistant-row', streaming };
  const recorded = assistant.progressSteps?.length ? assistant.progressSteps : (assistant.metadata?.progressSteps ?? []);
  const selector = `[data-message-id="${CSS.escape(String(assistant.messageId))}"]:not([data-testid="progress-steps-toggle"])`;
  const holder = document.querySelector(selector);
  return {
    ready: assistant.loading !== true && streaming !== true && Boolean(assistant.content),
    streaming,
    assistantRows: assistants.length,
    reply: assistant.content,
    sources: (assistant.sources ?? []).map((s) => ({ index: s.index, type: s.type, url: s.url, title: s.title })),
    citationAudit: assistant.citationAudit ?? null,
    steps: recorded.filter((step) => String(step.step_key ?? '').includes('web_fetch')),
    links: holder
      ? [...holder.querySelectorAll('a[href]')].map((a) => ({ href: a.getAttribute('href'), text: (a.textContent ?? '').trim() }))
      : null,
  };
})()"""

_UNFOLDED_PANEL_TEXT_JS = """(() => {
  const toggle = document.querySelector('[data-testid="progress-steps-toggle"]');
  const panel = document.querySelector('[data-testid="progress-steps-panel"]');
  const unfolded = toggle?.getAttribute('data-expanded') === 'true';
  return { ready: unfolded && panel instanceof HTMLElement, text: panel instanceof HTMLElement ? panel.innerText : null };
})()"""


@dataclass(frozen=True)
class WebFetchTurn:
    """One turn read from both sides: the server's stored message, and the page the turn was streamed to."""

    chat_id: str
    reply: str
    steps: list[dict[str, object]]
    copy_holders: list[str]  # the tool of every stored step that holds a stored full copy, web_fetch's or not
    sources: list[dict[str, object]]
    page: dict[str, object]
    seen: dict[str, object]


def step_urls(step: dict[str, object]) -> list[str]:
    """The urls a stored web_fetch step lists: what the card shows of the call's ``urls``."""
    items = step.get("items")
    return [str(item["url"]) for item in items if isinstance(item, dict) and "url" in item] if isinstance(items, list) else []


def citation_chips(page: dict[str, object], source_urls: list[str]) -> list[dict[str, object]]:
    """The reply's links that point at one of ``source_urls``: what a user sees as the numbered source chips."""
    links = page.get("links")
    chips = [link for link in links if isinstance(link, dict)] if isinstance(links, list) else []
    return [chip for chip in chips if any(str(chip.get("href", "")).startswith(url) for url in source_urls)]


def read_reply_row(client: ChromeMcpClient, page: McpPage, *, page_url: str | None = None) -> dict[str, object]:
    """The page's account of the newest reply, once the page holds it complete."""
    return wait_for_state(client, page, _REPLY_ROW_JS, timeout_sec=_PAGE_SETTLE_TIMEOUT_SEC, page_url=page_url)


def panel_text(client: ChromeMcpClient, page: McpPage) -> str:
    """Unfold the progress panel (once) and return its words."""
    wait_for_state(client, page, EXPAND_PROGRESS_PANEL_JS, timeout_sec=30.0)
    unfolded = wait_for_state(client, page, _UNFOLDED_PANEL_TEXT_JS, timeout_sec=30.0)
    return str(unfolded["text"])


def _finished_assistants(chat_id: str, api_url: str) -> list[dict[str, object]]:
    finished: list[dict[str, object]] = []
    for message in stored_messages(chat_id, api_url):
        metadata = message.get("metadata")
        if (
            message.get("role") == "assistant"
            and isinstance(metadata, dict)
            and metadata.get("completionStatus") in _FINISHED_STATUSES
        ):
            finished.append(message)
    return finished


def _wait_stored_turn(chat_id: str, api_url: str, turn_count: int) -> dict[str, object]:
    """The newest stored assistant message once the chat holds ``turn_count`` finished ones; it must have ended complete."""
    deadline = time.monotonic() + _STORED_TURN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        heartbeat_once()
        finished = _finished_assistants(chat_id, api_url)
        if len(finished) >= turn_count:
            newest = finished[-1]
            metadata = newest["metadata"]
            assert isinstance(metadata, dict) and metadata.get("completionStatus") == "complete", (
                f"turn {turn_count} did not end complete: {newest!r}"
            )
            return newest
        time.sleep(2.0)
    raise AssertionError(
        f"no finished assistant turn {turn_count} within {_STORED_TURN_TIMEOUT_SEC}s; messages={stored_messages(chat_id, api_url)!r}"
    )


def _stored_steps(metadata: dict[str, object]) -> list[dict[str, object]]:
    recorded = metadata.get("progressSteps")
    return [step for step in recorded if isinstance(step, dict)] if isinstance(recorded, list) else []


def _stored_web_fetch_steps(metadata: dict[str, object]) -> list[dict[str, object]]:
    return [step for step in _stored_steps(metadata) if "web_fetch" in str(step.get("step_key"))]


def _stored_sources(metadata: dict[str, object]) -> list[dict[str, object]]:
    sources = metadata.get("sources")
    return [source for source in sources if isinstance(source, dict)] if isinstance(sources, list) else []


class WebFetchChat:
    """A new chat of an agent that holds web_fetch_tool and runs its calls without asking; each ``send`` is one more turn."""

    def __init__(
        self, tmp_path: Path, ledger: E2EResourceLedger, prefix: str, *, network_blocklist: tuple[str, ...] = ()
    ) -> None:
        self._api_url = get_e2e_api_url()
        self._ui_url = get_e2e_ui_url()
        self._agent_id = setup_auto_approving_agent(ledger, _SYSTEM_PROMPT, (), network_blocklist=network_blocklist)
        self._probe = new_agent_chat(tmp_path, ledger, prefix, self._agent_id)
        self._turns_sent = 0

    @property
    def chat_id(self) -> str:
        return self._probe.chat_id

    @property
    def chat_url(self) -> str:
        return f"{self._ui_url.rstrip('/')}{self._probe.ui_path}"

    def backend_log(self, limit: int = 200) -> str:
        """The newest ``limit`` lines the private backend logged since this chat was opened."""
        return backend_log_since(self._api_url, self._probe.log_offset, limit=limit)

    def send(
        self,
        prompt: str,
        *,
        inspect: Callable[[ChromeMcpClient, McpPage, WebFetchChat], dict[str, object]] | None = None,
    ) -> WebFetchTurn:
        """Send ``prompt`` from the composer of this chat; read the turn from both sides once it has settled.

        ``inspect`` runs against the open page after that, with this chat; what it returns is the turn's ``seen``.
        """
        self._turns_sent += 1
        turns: list[WebFetchTurn] = []

        def read_settled_turn(client: ChromeMcpClient, page: McpPage) -> None:
            stored = _wait_stored_turn(self.chat_id, self._api_url, self._turns_sent)
            metadata = stored["metadata"]
            assert isinstance(metadata, dict), stored
            wait_until_not_streaming(client, page)
            row = read_reply_row(client, page)
            steps = row["steps"]
            assert isinstance(steps, list), row
            turns.append(
                WebFetchTurn(
                    chat_id=self.chat_id,
                    reply=str(stored.get("content") or stored.get("message") or ""),
                    steps=_stored_web_fetch_steps(metadata),
                    copy_holders=[str(step.get("tool_name")) for step in _stored_steps(metadata) if step.get("evicted_file_ref")],
                    sources=_stored_sources(metadata),
                    page=row,
                    seen=inspect(client, page, self) if inspect is not None else {},
                )
            )

        drive_chat_turn(
            self._ui_url,
            self._probe,
            prompt,
            invoke_skill=False,
            before_send=agent_bound(self._agent_id),
            while_open=read_settled_turn,
        )
        if not turns:
            pytest.fail(f"the page was left before turn {self._turns_sent} was read; chat={self.chat_id}")
        return turns[0]


def read_with_web_fetch(
    tmp_path: Path,
    ledger: E2EResourceLedger,
    prefix: str,
    prompt: str,
    *,
    network_blocklist: tuple[str, ...] = (),
    inspect: Callable[[ChromeMcpClient, McpPage, WebFetchChat], dict[str, object]] | None = None,
) -> WebFetchTurn:
    """Send ``prompt`` as the only message of a new web_fetch chat and read the turn from both sides."""
    return WebFetchChat(tmp_path, ledger, prefix, network_blocklist=network_blocklist).send(prompt, inspect=inspect)
