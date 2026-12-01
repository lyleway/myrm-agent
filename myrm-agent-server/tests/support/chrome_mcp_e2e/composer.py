"""The chat composer: type into it, pick from its popovers, send a live turn, and read what the chat sends, shows and answers.

Nothing about the product is stubbed. The agent-stream request body is captured by wrapping ``window.fetch``, a turn is sent
through the real E2E bridge with the live profile, and what the user sees (a toast, the reply) is read from the page, what the
server kept of a turn from the stored chat. A mention token only counts while its text is still in the composer, so the
helpers type through the controlled input instead of writing the store. The prior chat to mention is seeded here too, because
the ``@chat:`` picker finds it reliably only by the marker its messages carry.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from chrome_mcp.client import ChromeMcpClient, McpPage

from .api import http_json
from .chat_search import new_marker
from .parallel_load import _warm_ui_parallel_wait_sec
from .probe_result import _coerce_evaluate_result
from .wait_state import wait_for_state
from .warm_ui import warm_ui_route

_COMPOSER_READY_JS = """(() => ({
  ready: !!document.querySelector('[data-chat-input]') && !!window.__MYRM_E2E_CHAT__,
  hasInput: !!document.querySelector('[data-chat-input]'),
  hasBridge: !!window.__MYRM_E2E_CHAT__,
}))()"""

_FETCH_HOOK_JS = """(() => {
  window.__MYRM_STREAM_CAPTURE__ = [];
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const response = await nativeFetch(...args);
    try {
      const input = args[0];
      const url = typeof input === 'string' ? input : input?.url || '';
      if (url.includes('/agents/agent-stream')) {
        const init = args[1];
        const rawBody = init && typeof init === 'object' ? init.body : null;
        if (typeof rawBody === 'string' && rawBody.trim()) {
          window.__MYRM_STREAM_CAPTURE__.push({
            url,
            body: JSON.parse(rawBody),
          });
        }
      }
    } catch {
      // ignore capture failures: the assertion fails on an empty capture
    }
    return response;
  };
  return { hooked: true };
})()"""


def _stream_capture_js(request_count: int) -> str:
    """The last captured request body, ready once the page has sent ``request_count`` agent-stream requests."""
    return f"""(() => {{
  const capture = window.__MYRM_STREAM_CAPTURE__ || [];
  const body = capture.length > 0 ? capture[capture.length - 1]?.body ?? null : null;
  const refs = body && Array.isArray(body.mention_references) ? body.mention_references : [];
  const agents = body && Array.isArray(body.mentioned_agent_ids) ? body.mentioned_agent_ids : [];
  return {{
    ready: capture.length >= {request_count},
    hasPriorChat: refs.some((r) => r?.type === 'prior_chat'),
    hasWiki: refs.some((r) => r?.type === 'wiki_concept'),
    refs,
    agents,
    incognito: body?.incognito_mode === true,
    userText: typeof body?.content === 'string' ? body.content : null,
  }};
}})()"""


def _mention_picked_js(reference_type: str) -> str:
    """Ready once the chat store holds a reference of ``reference_type``: what the send path turns into the request."""
    return f"""(() => {{
  const store = window.__myrmChatStore?.getState?.();
  const mentions = Array.isArray(store?.mentionReferences) ? store.mentionReferences : [];
  return {{
    ready: mentions.some((m) => m?.type === {json.dumps(reference_type)}),
    mentionTypes: mentions.map((m) => m?.type),
  }};
}})()"""


_INPUT_VALUE_JS = """(() => {
  const el = document.querySelector('[data-chat-input]');
  return { ok: Boolean(el), value: el?.value ?? '' };
})()"""

# Toasts live for seconds and the warning arrives with the first events of the stream, so a log fed by an observer outlives
# any polling interval.
_TOAST_WATCH_JS = """(() => {
  const seen = new Set();
  window.__MYRM_TOAST_LOG__ = [];
  const scan = () => {
    document.querySelectorAll('[data-sonner-toast]').forEach((el) => {
      const text = String(el.textContent || '').trim();
      if (text && !seen.has(text)) {
        seen.add(text);
        window.__MYRM_TOAST_LOG__.push(text);
      }
    });
  };
  new MutationObserver(scan).observe(document.body, { childList: true, subtree: true, characterData: true });
  scan();
  return { watching: true };
})()"""

# A turn that asks for a tool approval stops streaming without a reply and waits for an answer nobody here gives, so the
# poll ends on it instead of running out its whole timeout.
_LIVE_REPLY_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  const messages = Array.isArray(store?.messages) ? store.messages : [];
  const assistants = messages.filter((m) => m?.role === 'assistant');
  const last = assistants.length ? assistants[assistants.length - 1] : null;
  const streaming = Boolean(store?.isStreaming || store?.loading);
  const steps = Array.isArray(last?.progressSteps) ? last.progressSteps : [];
  const reply = String(last?.content || '').trim();
  const approvals = window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.();
  const pendingTools = Array.isArray(approvals?.tools) ? approvals.tools.map(String) : [];
  return {
    ready: pendingTools.length > 0 || (!streaming && reply.length > 0),
    streaming,
    reply,
    toolNames: steps.map((step) => step?.tool_name).filter(Boolean),
    pendingTools,
  };
})()"""


@dataclass(frozen=True)
class PriorChatSeed:
    """A seeded prior chat, the one-off token its messages end with, and the route of an empty chat to compose in."""

    prior_chat_id: str
    marker: str
    composer_path: str


def seed_prior_chat_for_composer(api_url: str, *, incognito: bool = False) -> PriorChatSeed:
    """Seed a prior chat tagged with a one-off marker and an empty composer chat, and warm the composer chat's route.

    An ``incognito`` composer chat mounts no memory tools, so whatever the model says about the prior chat's content it can
    only have taken from the turn itself.
    """
    marker = new_marker()
    query = f"marker={marker}&incognito_composer=true" if incognito else f"marker={marker}"
    seeded = http_json("POST", f"{api_url}/api/v1/chats/test/seed-prior-chat-fixture?{query}")
    assert isinstance(seeded, dict), seeded
    prior_chat_id = str(seeded.get("prior_chat_id") or "")
    composer_chat_id = str(seeded.get("composer_chat_id") or "")
    assert prior_chat_id.startswith("e2eprior") and composer_chat_id.startswith("e2ecomp"), seeded
    composer_path = str(seeded.get("ui_path") or f"/{composer_chat_id}")
    warm_ui_route(composer_path)
    return PriorChatSeed(prior_chat_id=prior_chat_id, marker=marker, composer_path=composer_path)


def _evaluate(client: ChromeMcpClient, page: McpPage, expression: str, *, timeout_sec: float) -> dict[str, object]:
    return _coerce_evaluate_result(client.evaluate(page, expression, timeout_sec=timeout_sec))


def wait_for_composer(client: ChromeMcpClient, page: McpPage) -> None:
    """Wait until the composer and the E2E chat bridge are both on the page."""
    ready = wait_for_state(client, page, _COMPOSER_READY_JS, timeout_sec=_warm_ui_parallel_wait_sec(90.0))
    assert ready.get("ready") is True, ready


def hook_agent_stream(client: ChromeMcpClient, page: McpPage) -> None:
    """Record the body of every agent-stream request the page makes from now on."""
    hooked = _evaluate(client, page, _FETCH_HOOK_JS, timeout_sec=10.0)
    assert hooked.get("hooked") is True, hooked


def watch_toasts(client: ChromeMcpClient, page: McpPage) -> None:
    """Log the text of every toast the page shows from now on."""
    watching = _evaluate(client, page, _TOAST_WATCH_JS, timeout_sec=10.0)
    assert watching.get("watching") is True, watching


def type_composer_text(client: ChromeMcpClient, page: McpPage, text: str) -> None:
    """Put ``text`` in the composer the way typing does: through the controlled input, with the caret at the end."""
    typed = _evaluate(
        client,
        page,
        f"""(() => {{
  const el = document.querySelector('[data-chat-input]');
  if (!el) return {{ ok: false, err: 'input-not-found' }};
  const proto = el instanceof HTMLTextAreaElement
    ? window.HTMLTextAreaElement.prototype
    : window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  if (!setter) return {{ ok: false, err: 'setter-not-found' }};
  el.focus();
  setter.call(el, {json.dumps(text)});
  const len = el.value.length;
  el.setSelectionRange(len, len);
  el.dispatchEvent(new Event('input', {{ bubbles: true }}));
  el.dispatchEvent(new Event('change', {{ bubbles: true }}));
  return {{ ok: true, value: el.value }};
}})()""",
        timeout_sec=10.0,
    )
    assert typed.get("ok") is True, typed


def _mention_item_js(needle: str, *, click: bool) -> str:
    return f"""(() => {{
  const items = Array.from(document.querySelectorAll('[data-mention-item]'));
  const match = items.find((item) => (item.textContent || '').includes({json.dumps(needle)}));
  if ({json.dumps(click)} && match) match.click();
  return {{ ready: Boolean(match), count: items.length, itemText: (match?.textContent || '').slice(0, 120) }};
}})()"""


def pick_mention(client: ChromeMcpClient, page: McpPage, typed: str, needle: str, reference_type: str) -> str:
    """Type the ``@`` query ``typed``, pick the popover entry that shows ``needle`` and return what the composer then holds.

    The pick counts once the chat store holds a ``reference_type`` reference, the thing the send path turns into the request.
    """
    type_composer_text(client, page, typed)
    listed = wait_for_state(client, page, _mention_item_js(needle, click=False), timeout_sec=_warm_ui_parallel_wait_sec(60.0))
    assert listed.get("ready") is True, listed
    clicked = _evaluate(client, page, _mention_item_js(needle, click=True), timeout_sec=15.0)
    assert clicked.get("ready") is True, clicked
    picked = wait_for_state(client, page, _mention_picked_js(reference_type), timeout_sec=_warm_ui_parallel_wait_sec(30.0))
    assert picked.get("ready") is True, picked
    composer = _evaluate(client, page, _INPUT_VALUE_JS, timeout_sec=10.0)
    assert composer.get("ok") is True, composer
    return str(composer.get("value") or "").strip()


def select_prior_chat_mention(client: ChromeMcpClient, page: McpPage, marker: str) -> str:
    """Type ``@chat:<marker>``, pick the history hit that shows ``marker`` and return what the composer then holds.

    The search runs over the message text, so a word every seed shares (the fixture's ``Alpha``) also finds the chats that
    earlier runs left behind, and the first hit is then someone else's chat; the seed's own ``marker`` finds only that seed.
    """
    return pick_mention(client, page, f"@chat:{marker}", marker, "prior_chat")


def _slash_item_js(command: str, *, click: bool) -> str:
    return f"""(() => {{
  const palette = document.querySelector('[data-testid="slash-command-palette"]');
  if (!palette) return {{ ready: false, ok: false, reason: 'no-palette' }};
  const items = Array.from(palette.querySelectorAll('[cmdk-item], [role="option"]'));
  const target = items.find((el) => (el.querySelector('span')?.textContent || '').trim() === {json.dumps("/" + command)});
  if (!target) return {{ ready: false, ok: false, reason: 'no-command-item', count: items.length }};
  if ({json.dumps(click)}) target.click();
  return {{ ready: true, ok: true }};
}})()"""


def pick_slash_command(client: ChromeMcpClient, page: McpPage, command: str, *, typed: str | None = None) -> None:
    """Type ``/<typed>`` (by default the command's own name, or one of its aliases) and pick ``/<command>`` from the slash palette."""
    type_composer_text(client, page, f"/{typed or command}")
    listed = wait_for_state(client, page, _slash_item_js(command, click=False), timeout_sec=_warm_ui_parallel_wait_sec(60.0))
    assert listed.get("ready") is True, listed
    picked = _evaluate(client, page, _slash_item_js(command, click=True), timeout_sec=15.0)
    assert picked.get("ok") is True, picked


def send_live_message(client: ChromeMcpClient, page: McpPage, message: str) -> None:
    """Send ``message`` through the product's own send path, in agent mode."""
    sent = _evaluate(
        client,
        page,
        f"""(async () => {{
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.sendChatMessage) return {{ ok: false, err: 'no-bridge' }};
  bridge.setActionMode?.('agent');
  return await bridge.sendChatMessage({json.dumps(message)}, {{ profile: 'live' }});
}})()""",
        timeout_sec=60.0,
    )
    assert sent.get("ok") is True, sent


def wait_for_stream_request(client: ChromeMcpClient, page: McpPage, *, request_count: int = 1) -> dict[str, object]:
    """The last agent-stream request body the page sent, once it has sent ``request_count`` of them, summed up for the checks."""
    captured = wait_for_state(client, page, _stream_capture_js(request_count), timeout_sec=_warm_ui_parallel_wait_sec(45.0))
    assert captured.get("ready") is True, captured
    return captured


def _sent_refs(captured: dict[str, object], reference_type: str) -> list[dict[str, object]]:
    refs = captured.get("refs")
    if not isinstance(refs, list):
        return []
    return [ref for ref in refs if isinstance(ref, dict) and ref.get("type") == reference_type]


def sent_wiki_concepts(captured: dict[str, object]) -> list[str]:
    """The concept names of the ``wiki_concept`` references in a captured agent-stream request, in the order sent."""
    return [str(ref.get("concept_name")) for ref in _sent_refs(captured, "wiki_concept")]


def sent_prior_chat_ids(captured: dict[str, object]) -> list[str]:
    """The ids of the chats the ``prior_chat`` references of a captured agent-stream request point at."""
    return [str(ref.get("path")) for ref in _sent_refs(captured, "prior_chat")]


def _line_number(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def sent_file_references(captured: dict[str, object]) -> list[tuple[str, int | None, int | None]]:
    """The ``(path, start_line, end_line)`` of the ``workspace_file`` references of a captured request, in the order sent."""
    return [
        (str(ref.get("path")), _line_number(ref.get("start_line")), _line_number(ref.get("end_line")))
        for ref in _sent_refs(captured, "workspace_file")
    ]


def sent_reference_count(captured: dict[str, object]) -> int:
    """How many references of any type a captured agent-stream request carries."""
    refs = captured.get("refs")
    return len(refs) if isinstance(refs, list) else 0


def sent_incognito(captured: dict[str, object]) -> bool:
    """Whether the captured agent-stream request told the server the chat is incognito."""
    return captured.get("incognito") is True


def _stored_messages(api_url: str, chat_id: str) -> list[dict[str, object]]:
    body = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}/messages")
    data = body.get("data") if isinstance(body, dict) else None
    messages = data.get("messages") if isinstance(data, dict) else None
    assert isinstance(messages, list), body
    return [message for message in messages if isinstance(message, dict)]


def stored_user_messages(api_url: str, chat_id: str) -> list[str]:
    """The text of every user message the server stored for ``chat_id``, oldest first: what a reload of the chat shows."""
    return [str(message.get("content")) for message in _stored_messages(api_url, chat_id) if message.get("role") == "user"]


def wait_for_stored_reply(api_url: str, chat_id: str, *, after: str, timeout_sec: float) -> str:
    """The reply the server stored to the user message ``after``, once it is there: what a reload of the chat shows.

    A follow-up turn is judged by what the server stored, not by what the page rendered: after every turn the E2E bridge keeps
    re-attaching to the chat for seconds, and an attach that lands in the next turn reads that turn's events next to the turn's own
    stream, so the page is not the only reader of the turn.
    """
    deadline = time.monotonic() + timeout_sec
    while True:
        messages = _stored_messages(api_url, chat_id)
        asked = [i for i, message in enumerate(messages) if message.get("role") == "user" and message.get("content") == after]
        if asked:
            replies = [
                str(message.get("content"))
                for message in messages[asked[-1] + 1 :]
                if message.get("role") == "assistant" and message.get("content")
            ]
            if replies:
                return replies[0]
        stored = [(message.get("role"), str(message.get("content"))[:60]) for message in messages[-3:]]
        assert time.monotonic() < deadline, (
            f"the server stored no reply to {after!r} within {timeout_sec}s; its last messages: {stored}"
        )
        time.sleep(1.0)


def wait_for_toast(client: ChromeMcpClient, page: McpPage, *needles: str, timeout_sec: float) -> str:
    """The text of the first toast that contains any of ``needles`` (one per language), once the page has shown it."""
    seen = wait_for_state(
        client,
        page,
        f"""(() => {{
  const log = window.__MYRM_TOAST_LOG__ || [];
  const needles = {json.dumps(list(needles))};
  const match = log.find((text) => needles.some((needle) => text.includes(needle)));
  return {{ ready: Boolean(match), match: match || null, log }};
}})()""",
        timeout_sec=timeout_sec,
    )
    assert seen.get("ready") is True, f"no toast containing any of {needles}: {seen}"
    return str(seen["match"])


def wait_for_live_reply(client: ChromeMcpClient, page: McpPage, *, timeout_sec: float) -> dict[str, object]:
    """The reply of the turn the page is running, once it has stopped streaming.

    A turn that stops to ask for a tool approval has no reply to wait for: it fails at once, naming the tools.
    """
    reply = wait_for_state(client, page, _LIVE_REPLY_JS, timeout_sec=timeout_sec)
    assert not reply.get("pendingTools"), f"the model reached for a tool and the turn waits for an approval: {reply}"
    assert reply.get("ready") is True, f"the turn produced no reply: {reply}"
    return reply
