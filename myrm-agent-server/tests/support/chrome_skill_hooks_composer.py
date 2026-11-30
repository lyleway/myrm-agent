"""The browser side of the skill-hooks Chrome E2E: everything a user does in the composer.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.chrome_skill_hooks_live_e2e (POS: SkillChat probe)
- tests.support.chrome_skill_hooks_slash_js (POS: page scripts of the slash step)
- tests.support.chrome_skill_hooks_observe (POS: persisted-message wait)

[OUTPUT]
- drive_chat_turn(): slash-pick the skill chip, optionally attach a file, type the request, press send; hooks run once the
  page is open (before the bridge attaches the chat), before sending, and while the page stays open after sending
- send_composer_text(): type a message into the composer of the chat that is already open and press the real send button (the
  next message of a page that stays open)
- TextAttachment: a small text file picked through the composer's real file input
- agent_bound(): a ``before_send`` hook that waits until the page runs the chat on the given agent (its tools reached the page)
- describe_page(): failure text for a turn the page sent: its requests, the stream events it saw, its open approvals
- TRANSCRIPT_CHIP_JS: the sent message renders the skill as a chip, not as the raw ``[use skill]`` text

[POS]
Shared by the Chrome E2E tests that send a turn through the real composer. Nothing here talks to the product API: the
composer, not a test shortcut, builds the wire message, so the explicit-invocation tag takes the same path as for a real user.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    dismiss_blocking_modals,
    get_e2e_api_url,
    open_mcp_page,
    wait_for_react_e2e_bridge,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_skill_hooks_live_e2e import SkillChat
from tests.support.chrome_skill_hooks_observe import (
    backend_log_offset,
    backend_log_since,
    wait_user_message_persisted,
)
from tests.support.chrome_skill_hooks_slash_js import (
    ATTACH_CHAT_PROBE,
    COMPOSER_READY_JS,
    PICK_SKILL_CHIP_JS,
    PREFETCH_SKILL_CATALOG_JS,
    TYPE_JS,
)

# A busy host can take a while to store the picked file; the pill stops spinning once the upload answered.
_ATTACHMENT_UPLOAD_TIMEOUT_SEC = 150.0


@dataclass(frozen=True)
class TextAttachment:
    """A text file the user attaches; a message with an attachment reaches the agent as content blocks."""

    name: str
    text: str


# --- real WebUI driving ----------------------------------------------------------------------------

# The composer's own file input, driven like the browser does when a user picks a file in the dialog.
_ATTACH_TEXT_FILE_JS = """((spec) => {
  const input = document.querySelector('input[type="file"]');
  if (!input) return { ok: false, err: 'file-input-missing' };
  const transfer = new DataTransfer();
  transfer.items.add(new File([spec.text], spec.name, { type: 'text/plain' }));
  input.files = transfer.files;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
  return { ok: true };
})"""

# The staged file shows up as a pill labelled with its name; the pill spins until the upload finished.
_ATTACHMENT_READY_JS = """((name) => {
  const labels = Array.from(document.querySelectorAll('p[title]'));
  const label = labels.find((el) => el.getAttribute('title') === name);
  const pill = label ? label.closest('div.rounded-full') : null;
  const uploading = Boolean(pill && pill.querySelector('.animate-spin'));
  return {
    ready: Boolean(label) && !uploading,
    staged: Boolean(label),
    uploading,
    titles: labels.slice(0, 8).map((el) => el.getAttribute('title')),
    spinners: document.querySelectorAll('.animate-spin').length,
  };
})"""

_USE_AGENT_MODE_JS = """(() => {
  window.__MYRM_E2E_CHAT__?.setActionMode?.('agent');
  return { ok: true };
})()"""

# Every change of the composer text in the chat store, with the call stack of whoever emptied it: a composer that
# is typed into and then found empty was cleared by the page, and the stack says by which code.
_TRACE_INPUT_JS = """(() => {
  const store = window.__myrmChatStore;
  if (!store) return { ok: false, err: 'no-store' };
  if (window.__MYRM_INPUT_CHANGES__) return { ok: true };
  const changes = (window.__MYRM_INPUT_CHANGES__ = []);
  store.subscribe((state, previous) => {
    if (state.inputMessage === previous.inputMessage) return;
    const entry = { at: Math.round(performance.now()), length: (state.inputMessage ?? '').length, chatId: state.chatId ?? null };
    if (!state.inputMessage) {
      entry.stack = String(new Error().stack).split('\\n').slice(2, 10).map((line) => line.trim().slice(0, 150));
    }
    changes.push(entry);
  });
  return { ok: true };
})()"""

# A typed URL makes the composer ask whether to attach it with an @ mention; "No" keeps it as plain text.
_DISMISS_LINK_PROMPT_JS = """(() => {
  const checkbox = document.querySelector('#dontRemindAgain');
  if (!checkbox) return { ready: false };
  const dialog = checkbox.closest('[role="dialog"]');
  const keepAsText = dialog ? dialog.querySelector('button.rounded-full') : null;
  if (!keepAsText) return { ready: false };
  keepAsText.click();
  return { ready: true };
})()"""

# ``wire`` is what the composer will hand to the chat store: the typed text behind the ``[use skill]`` chip.
_SEND_READY_JS = """((text) => {
  const send = document.querySelector('button.message-send-btn');
  const wire = window.__MYRM_E2E_CHAT__?.peekOutboundUserMessage?.() ?? '';
  const linkPromptOpen = Boolean(document.querySelector('#dontRemindAgain'));
  return { ready: Boolean(send) && !send.disabled && !linkPromptOpen && wire.includes(text), wire };
})"""

# Pass-through trace of every request the page makes after the click, so a message the server never stored
# can be told apart from one the page never sent.
_CLICK_SEND_JS = """(() => {
  const send = document.querySelector('button.message-send-btn');
  if (!send || send.disabled) {
    // Tells a composer re-created after typing (a new node without the typed mark) from an empty composer or a running turn.
    const input = document.querySelector('[data-chat-input]');
    const state = window.__myrmChatStore?.getState?.();
    return {
      ok: false, err: 'send-button-unavailable', hasButton: Boolean(send), disabled: send?.disabled ?? null,
      composerText: input?.value ?? null, sameNodeAsTyped: Boolean(input?.__myrmE2eTyped),
      hydrationsSinceTyping: window.__MYRM_E2E_HYDRATIONS_SINCE_TYPING__?.() ?? null,
      storeInput: state?.inputMessage ?? null, loading: Boolean(state?.loading),
      pageErrors: window.__MYRM_DIAG_ERRORS__ ?? null,
    };
  }
  if (!window.__MYRM_SEND_TRACE__) {
    const trace = (window.__MYRM_SEND_TRACE__ = []);
    const original = window.fetch;
    window.fetch = async (...args) => {
      const target = args[0];
      const record = {
        url: String(target?.url ?? target).slice(-140),
        method: String(args[1]?.method ?? target?.method ?? 'GET'),
        at: Math.round(performance.now()),
      };
      trace.push(record);
      try {
        const response = await original.apply(window, args);
        record.status = response.status;
        record.ms = Math.round(performance.now()) - record.at;
        if (/agents\\/suggestions/.test(record.url)) {
          // Whether the lite model filed any question decides if a chip can appear at all.
          response.clone().text().then((text) => { record.body = text.slice(0, 300); }).catch(() => {});
        }
        if (/agent-stream/.test(record.url) && response.body) {
          // The first chunk of a stream says whether it was accepted or answered with a terminal error envelope.
          response.clone().body.getReader().read()
            .then(({ value }) => { record.firstChunk = new TextDecoder().decode(value ?? new Uint8Array()).slice(0, 240); })
            .catch(() => {});
        }
        return response;
      } catch (error) {
        record.error = String(error).slice(0, 160);
        record.ms = Math.round(performance.now()) - record.at;
        throw error;
      }
    };
    const consoleError = console.error;
    console.error = (...logged) => {
      trace.push({ console: logged.map((part) => String(part)).join(' ').slice(0, 200), at: Math.round(performance.now()) });
      consoleError.apply(console, logged);
    };
    window.addEventListener('unhandledrejection', (event) => trace.push({ rejection: String(event.reason).slice(0, 200) }));
    window.addEventListener('error', (event) => trace.push({ error: String(event.message).slice(0, 200) }));
  }
  send.click();
  return { ok: true };
})()"""

# What the page itself believes happened to the message that was just sent (for a failed persistence wait).
_SEND_DIAGNOSTICS_JS = """(() => {
  const snap = window.__MYRM_E2E_CHAT__?.turnSnapshot?.() ?? {};
  const send = document.querySelector('button.message-send-btn');
  const notices = Array.from(document.querySelectorAll('[role="alert"], [data-sonner-toast]'))
    .map((el) => (el.textContent || '').trim().slice(0, 160))
    .slice(0, 4);
  return {
    // A changed timeOrigin means the document reloaded after the composer was typed into.
    timeOrigin: performance.timeOrigin,
    hasBridge: Boolean(window.__MYRM_E2E_CHAT__),
    domInput: document.querySelector('[data-chat-input]')?.value ?? null,
    storeInput: window.__MYRM_E2E_CHAT__?.getInputMessage?.() ?? null,
    apiBase: window.__MYRM_E2E_API_BASE__ ?? null,
    runtimeId: window.__MYRM_E2E_RUNTIME__?.runtimeId ?? null,
    chatId: snap.chatId ?? null,
    userCount: snap.userCount ?? null,
    isStreaming: snap.isStreaming ?? null,
    sendButtonDisabled: send ? send.disabled : null,
    notices,
    approvalQueueLen: window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.().queueLen ?? null,
    sseTail: (window.__MYRM_E2E_CHAT__?.sseSnapshot?.() ?? []).slice(-40),
    // Without the pollers, the send's own requests are still in the tail after a minute of waiting.
    requests: (window.__MYRM_SEND_TRACE__ ?? [])
      .filter((entry) => !entry.url || !/health\\/liveness|_rsc=|browser\\/spaces|dev-ports|loop\\/status|\\/tasks\\?/.test(entry.url))
      .slice(-40),
    composerChanges: (window.__MYRM_INPUT_CHANGES__ ?? []).slice(-12),
  };
})()"""

TRANSCRIPT_CHIP_JS = """(() => {
  const chips = document.querySelector('[data-testid="skill-activation-chips"]');
  const bubble = document.querySelector('[data-message-id]');
  const text = (bubble?.textContent || '').trim();
  return { ready: Boolean(chips) && Boolean(text), hasRawUsePrefix: /\\[use\\s/i.test(text), text };
})()"""


def _call(js_function: str, argument: object) -> str:
    return f"({js_function})({json.dumps(argument)})"


_AGENT_BOUND_JS = """((agentId) => {
  const bound = window.__myrmChatStore?.getState?.()?.agentConfig?.agentId ?? null;
  return { ready: bound === agentId, bound };
})"""


def agent_bound(agent_id: str) -> Callable[[ChromeMcpClient, McpPage], None]:
    """A ``before_send`` hook that waits until the page runs the chat on ``agent_id``: a message sent earlier runs on the defaults."""

    def wait_until_bound(client: ChromeMcpClient, page: McpPage) -> None:
        bound = wait_for_state(client, page, _call(_AGENT_BOUND_JS, agent_id), timeout_sec=90.0)
        assert bound.get("ready") is True, bound

    return wait_until_bound


def send_composer_text(client: ChromeMcpClient, page: McpPage, user_text: str, *, skill_name: str | None = None) -> str:
    """Type ``user_text`` into the composer of the open chat and press the real send button; returns the wire message.

    The composer, not a test shortcut, builds the wire. ``skill_name`` is the skill whose chip the message must carry;
    without it the message must carry none.
    """
    client.evaluate(page, _USE_AGENT_MODE_JS, timeout_sec=15.0)
    client.evaluate(page, _TRACE_INPUT_JS, timeout_sec=15.0)
    typed = client.evaluate(page, _call(TYPE_JS, user_text), timeout_sec=15.0)
    assert isinstance(typed, dict) and typed.get("ok") is True, typed
    if "://" in user_text:
        wait_for_state(client, page, _DISMISS_LINK_PROMPT_JS, timeout_sec=15.0)
    try:
        ready = wait_for_state(client, page, _call(_SEND_READY_JS, user_text), timeout_sec=30.0)
    except AssertionError as failure:
        pytest.fail(f"{failure}\ncomposer was typed into: {typed}\n{describe_page(client, page)}")
    wire = str(ready.get("wire", ""))
    if skill_name is not None:
        assert wire.startswith(f"[use {skill_name}]"), ready
    else:
        assert "[use " not in wire, ready
    # Zero unless the page re-created the chat view (and the composer in it) between typing and pressing send.
    recreated = client.evaluate(page, "window.__MYRM_E2E_HYDRATIONS_SINCE_TYPING__?.() ?? null", timeout_sec=15.0)
    sent = client.evaluate(page, _CLICK_SEND_JS, timeout_sec=15.0)
    assert isinstance(sent, dict) and sent.get("ok") is True, sent
    print(f"E2E_COMPOSER_RECREATIONS_SINCE_TYPING: {recreated}", flush=True)
    print(f"E2E_WIRE_MESSAGE: {wire[:400]}", flush=True)
    if len(wire) > 400:
        print(f"E2E_WIRE_MESSAGE_LENGTH: {len(wire)} chars", flush=True)
    return wire


def drive_chat_turn(
    ui_url: str,
    probe: SkillChat,
    user_text: str,
    *,
    invoke_skill: bool = True,
    attachment: TextAttachment | None = None,
    spilled: bool = False,
    after_open: Callable[[ChromeMcpClient, McpPage], None] | None = None,
    before_send: Callable[[ChromeMcpClient, McpPage], None] | None = None,
    while_open: Callable[[ChromeMcpClient, McpPage], None] | None = None,
) -> str:
    """Act like a user: slash-pick the skill chip, attach a file, type the request, press send; returns the wire.

    ``invoke_skill=False`` sends a plain message (a follow-up turn that does not invoke the skill).
    ``spilled`` for a request over the Context Guard's cap: the server stores a file reference behind the tag.
    ``after_open`` runs as soon as the page is open, before the test bridge attaches it to the chat: it sees what the
    page's own route made of the address (the attach would cover for a route that did not open the chat).
    ``before_send`` runs once the chat is attached and the composer is ready, for example to wait until the
    agent's own configuration (its tools) has reached the page: a message sent earlier runs on the defaults.
    ``while_open`` runs after sending, with the page still open (approval cards live there). The call returns when
    ``while_open`` does, without waiting for the turn to close: a declined approval can leave the model retrying onto a
    new card that the next turn's page then picks up, so a test puts the declining turn last.
    """
    chat_id, skill_name = probe.chat_id, probe.skill_name
    chat_url = f"{ui_url.rstrip('/')}{probe.ui_path}"
    warm_ui_route(probe.ui_path)
    with open_mcp_page(chat_url, timeout_ms=120_000) as (client, page):
        dismiss_blocking_modals(client, page, recover_url=chat_url)
        if after_open is not None:
            after_open(client, page)
        bridge = wait_for_react_e2e_bridge(client, page, timeout_sec=90.0, page_url=chat_url)
        assert bridge.get("ready") is True, json.dumps(bridge, ensure_ascii=False)
        attached = wait_for_state(
            client,
            page,
            ATTACH_CHAT_PROBE.format(chat_id_json=json.dumps(chat_id)),
            timeout_sec=90.0,
            page_url=chat_url,
        )
        assert attached.get("ready") is True, attached
        wait_for_state(client, page, COMPOSER_READY_JS, timeout_sec=120.0)
        if before_send is not None:
            before_send(client, page)
        prefetched = client.evaluate(page, PREFETCH_SKILL_CATALOG_JS, timeout_sec=60.0)
        assert isinstance(prefetched, dict) and prefetched.get("ok") is True, prefetched

        if invoke_skill:
            # The palette is private to this probe's backend, so the skill's unique prefix selects exactly one entry.
            slash_query = skill_name.split("-")[0]
            typed = client.evaluate(page, _call(TYPE_JS, "/" + slash_query), timeout_sec=15.0)
            assert isinstance(typed, dict) and typed.get("ok") is True, typed
            chip = wait_for_state(client, page, _call(PICK_SKILL_CHIP_JS, slash_query), timeout_sec=60.0)
            pending = chip.get("pendingSkillNames")
            assert isinstance(pending, list) and any(skill_name in str(name) for name in pending), chip

        if attachment is not None:
            spec = {"name": attachment.name, "text": attachment.text}
            log_offset = backend_log_offset(get_e2e_api_url())
            attached_file = client.evaluate(page, _call(_ATTACH_TEXT_FILE_JS, spec), timeout_sec=15.0)
            assert isinstance(attached_file, dict) and attached_file.get("ok") is True, attached_file
            try:
                wait_for_state(
                    client,
                    page,
                    _call(_ATTACHMENT_READY_JS, attachment.name),
                    timeout_sec=_ATTACHMENT_UPLOAD_TIMEOUT_SEC,
                )
            except AssertionError as failure:
                pytest.fail(
                    f"{failure}\n{describe_page(client, page)}\n"
                    f"--- backend log since the file was picked ---\n{backend_log_since(get_e2e_api_url(), log_offset)}"
                )

        wire = send_composer_text(client, page, user_text, skill_name=skill_name if invoke_skill else None)
        try:
            wait_user_message_persisted(
                chat_id,
                get_e2e_api_url(),
                wire,
                exact=attachment is None,
                spilled=spilled,
            )
        except pytest.fail.Exception as failure:
            pytest.fail(f"{failure}\n{describe_page(client, page)}")
        if while_open is not None:
            while_open(client, page)
        return wire


def describe_page(client: ChromeMcpClient, page: McpPage) -> str:
    """What the page itself believes about the turn it sent: requests it made, stream events it saw, open approvals."""
    state = client.evaluate(page, _SEND_DIAGNOSTICS_JS, timeout_sec=15.0)
    return f"browser state: {json.dumps(state, ensure_ascii=False)}"
