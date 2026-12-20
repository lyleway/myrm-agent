"""Chrome LIVE E2E support: a model reads pages through web_fetch_tool in the chat page, and what each turn left behind.

[INPUT]
- tests.support.chrome_chat_page_observe (POS: the page has stopped streaming)
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.chrome_skill_hooks_composer (POS: drive_chat_turn, agent_bound)
- tests.support.chrome_skill_hooks_live_e2e (POS: agent and chat setup)
- tests.support.chrome_skill_hooks_observe (POS: stored chat)
- tests.support.evicted_drawer_selectors (POS: unfolding the progress panel)

[OUTPUT]
- WebFetchChat: a new chat of an agent that holds web_fetch_tool (and, when given, a network blocklist of hosts it must
  never read, a capability set that leaves web_fetch_tool out, or a prebuilt skill that every message invokes from the
  composer's slash palette); ``send`` puts one message through the real composer
  and returns the turn once its server run is stored and the page has settled (``hook_stream`` records the agent-stream
  request bodies the page sends, for ``inspect`` to read); ``backend_log`` is what the private backend logged since the
  chat opened. The agent runs on the model the process environment names (see tests.support.scripted_web_fetch_model for
  a scripted one)
- WebFetchTurn: the stored turn (reply, web_fetch steps, the tool of each step that holds a stored full copy, citation
  sources) and the page's own account of it (the store's row of the reply, the links the reply shows, whatever the node's
  ``inspect`` read off the open page)
- read_with_web_fetch(): the one-turn case of WebFetchChat; EXAMPLE_PAGE_PROMPT: the one-page, cited-answer request
- read_reply_row(): the page's account of the newest reply, read again (after a reload, for one)
- panel_text(): the words of the unfolded progress panel
- step_urls() / citation_chips(): the urls one stored step lists / the reply's links that are citation chips
- split_delivery(): the pages a tool result delivered to the model, and its notice about the urls it could not read
- assert_every_marker_resolves() / print_turn_evidence(): the citation audit of a reply / the turn's evidence lines

[POS]
Shared by the web_fetch chat nodes under tests/e2e/. Each turn is sent through the real composer; the stored turn is read
through the product API, the page through its own store and DOM.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import wait_until_not_streaming
from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    composer,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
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
_FAILED_MARK = "Could not retrieve content from"  # the tool's own words for the urls it could not read
_STORED_TURN_TIMEOUT_SEC = 300.0
_PAGE_SETTLE_TIMEOUT_SEC = 90.0
_FINISHED_STATUSES = ("complete", "error", "cancelled")

# The row the page's store holds for the newest reply, with the links its rendered reply shows. A streamed turn's user
# message and its reply share one message id, so the id alone also finds the user's row: the reply's elements are those
# carrying the id that do not show the words the user asked with (letters and digits only, so markup and spacing play no
# part; the model's own markup is never matched). The progress toggle carries the id too and is left out. A reloaded page
# has no test bridge to ask whether it streams, so only a reply the bridge reports as streaming is not ready.
_REPLY_ROW_JS = r"""(() => {
  const state = window.__myrmChatStore?.getState?.();
  const rows = state?.messages ?? [];
  const assistants = rows.filter((row) => row.role === 'assistant');
  const users = rows.filter((row) => row.role === 'user');
  const assistant = assistants[assistants.length - 1];
  const streaming = window.__MYRM_E2E_CHAT__?.turnSnapshot?.().isStreaming ?? null;
  if (!assistant) return { ready: false, reason: 'no-assistant-row', streaming };
  const recorded = assistant.progressSteps?.length ? assistant.progressSteps : (assistant.metadata?.progressSteps ?? []);
  const selector = `[data-message-id="${CSS.escape(String(assistant.messageId))}"]:not([data-testid="progress-steps-toggle"])`;
  const fold = (text) => String(text ?? '').normalize('NFKC').replace(/[^\p{L}\p{N}]+/gu, '').toLowerCase();
  const asked = fold(users[users.length - 1]?.content).slice(0, 30);
  const holders = [...document.querySelectorAll(selector)].filter((el) => !asked || !fold(el.innerText).includes(asked));
  return {
    ready: assistant.loading !== true && streaming !== true && Boolean(assistant.content),
    streaming,
    assistantRows: assistants.length,
    reply: assistant.content,
    sources: (assistant.sources ?? []).map((s) => ({ index: s.index, url: s.url, title: s.title })),
    citationAudit: assistant.citationAudit ?? null,
    steps: recorded.filter((step) => String(step.step_key ?? '').includes('web_fetch')),
    links: holders.length
      ? [...new Set(holders.flatMap((el) => [...el.querySelectorAll('a[href]')]))].map((a) => ({
          href: a.getAttribute('href'),
          text: (a.textContent ?? '').trim(),
        }))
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
    """The reply's links that point at one of ``source_urls`` and are labelled with a number: the source chips a user sees.

    A link the model wrote itself carries words, not the source's number, so it is no chip.
    """
    links = page.get("links")
    chips = [link for link in links if isinstance(link, dict)] if isinstance(links, list) else []
    return [
        chip
        for chip in chips
        if str(chip.get("text", "")).isdigit() and any(str(chip.get("href", "")).startswith(url) for url in source_urls)
    ]


def split_delivery(tool_text: str) -> tuple[str, str]:
    """The pages a tool result delivered to the model, and its notice about the urls it could not read (empty when none)."""
    pages, mark, failed = tool_text.partition(_FAILED_MARK)
    return pages, mark + failed


def assert_every_marker_resolves(turn: WebFetchTurn) -> dict[str, object]:
    """The page audited the reply's citation markers against its source cards: none may be left without a card."""
    audit = turn.page["citationAudit"]
    assert isinstance(audit, dict), f"the page holds no citation audit of the reply: {turn.page!r}"
    assert audit["unresolved"] == 0, f"the reply carries markers that match no source card: {audit} reply={turn.reply!r}"
    return audit


def print_turn_evidence(label: str, turn: WebFetchTurn) -> None:
    """Print the turn's steps, sources, audit and reply under ``E2E_WEB_FETCH_<label>_*`` for the run log."""
    print(f"E2E_WEB_FETCH_{label}_STEPS[{turn.chat_id}]: {json.dumps(turn.steps, ensure_ascii=False)[:900]}", flush=True)
    print(f"E2E_WEB_FETCH_{label}_SOURCES[{turn.chat_id}]: {json.dumps(turn.page['sources'], ensure_ascii=False)}", flush=True)
    print(f"E2E_WEB_FETCH_{label}_AUDIT[{turn.chat_id}]: {turn.page['citationAudit']}", flush=True)
    print(f"E2E_WEB_FETCH_{label}_REPLY[{turn.chat_id}]: {turn.reply[:500]}", flush=True)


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


def _bound_and_hooked(agent_id: str) -> Callable[[ChromeMcpClient, McpPage], None]:
    """A ``before_send`` hook: wait until the page runs the chat on ``agent_id``, then record the agent-stream bodies it sends."""
    wait_until_bound = agent_bound(agent_id)

    def hook(client: ChromeMcpClient, page: McpPage) -> None:
        wait_until_bound(client, page)
        composer.hook_agent_stream(client, page)

    return hook


def _payload(reply: object) -> dict[str, object]:
    """The body of an API reply, whether or not the server wraps it in ``data``."""
    assert isinstance(reply, dict), reply
    data = reply.get("data")
    return data if isinstance(data, dict) else reply


def _bind_prebuilt_skill(api_url: str, agent_id: str, skill_id: str) -> None:
    """Switch the prebuilt skill on as a user does, then make it one of the agent's own.

    Enabling a skill that declares permissions switches nothing on and names them; approving them is the user's step in
    the permission dialog, and only the enable after it takes (a runtime that kept an earlier approval enables at once).
    The guard around a loaded skill refuses a tool whose permission was not approved. The slash palette lists an agent's
    own skills.
    """
    skill_url = f"{api_url}/api/v1/skills/{skill_id}"
    enabled = _payload(http_json("POST", f"{skill_url}/enable"))
    if enabled.get("pending_approval") is True:
        declared = enabled.get("required_permissions")
        assert isinstance(declared, list) and declared, enabled
        granted = http_json("POST", f"{skill_url}/permissions/grant", body={"permissions": declared})
        assert isinstance(granted, dict) and granted.get("success") is True, granted
        enabled = _payload(http_json("POST", f"{skill_url}/enable"))
    assert enabled.get("enabled") is True, enabled
    bound = http_json("PUT", f"{api_url}/api/v1/user-agents/{agent_id}", body={"skill_ids": [skill_id]})
    assert isinstance(bound, dict) and bound.get("success") is not False, bound


class WebFetchChat:
    """A new chat of an agent that holds web_fetch_tool and runs its calls without asking; each ``send`` is one more turn.

    ``capabilities``, when given, is the only set the agent holds: one without ``net_fetch`` has no web_fetch_tool.
    ``skill`` names a prebuilt skill the agent owns; every ``send`` picks its chip from the slash palette first.
    """

    def __init__(
        self,
        tmp_path: Path,
        ledger: E2EResourceLedger,
        prefix: str,
        *,
        network_blocklist: tuple[str, ...] = (),
        capabilities: tuple[str, ...] = (),
        skill: str = "",
    ) -> None:
        self._api_url = get_e2e_api_url()
        self._ui_url = get_e2e_ui_url()
        self._agent_id = setup_auto_approving_agent(
            ledger, _SYSTEM_PROMPT, (), network_blocklist=network_blocklist, capabilities=capabilities
        )
        if skill:
            _bind_prebuilt_skill(self._api_url, self._agent_id, skill)
        self._probe = replace(new_agent_chat(tmp_path, ledger, prefix, self._agent_id), skill_name=skill)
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
        hook_stream: bool = False,
        inspect: Callable[[ChromeMcpClient, McpPage, WebFetchChat], dict[str, object]] | None = None,
    ) -> WebFetchTurn:
        """Send ``prompt`` from the composer of this chat; read the turn from both sides once it has settled.

        ``hook_stream`` records the body of the agent-stream request the page sends, so ``inspect`` can read what the
        composer made of the typed text (``composer.wait_for_stream_request``). ``inspect`` runs against the open page
        after the turn has settled, with this chat; what it returns is the turn's ``seen``.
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
            invoke_skill=bool(self._probe.skill_name),
            before_send=_bound_and_hooked(self._agent_id) if hook_stream else agent_bound(self._agent_id),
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
    hook_stream: bool = False,
    inspect: Callable[[ChromeMcpClient, McpPage, WebFetchChat], dict[str, object]] | None = None,
) -> WebFetchTurn:
    """Send ``prompt`` as the only message of a new web_fetch chat and read the turn from both sides."""
    chat = WebFetchChat(tmp_path, ledger, prefix, network_blocklist=network_blocklist)
    return chat.send(prompt, hook_stream=hook_stream, inspect=inspect)
