"""Page side of the live revert and rewind flows: the scripts that run in the chat page and the helpers that run them.

[INPUT]
- cdp_chat.mcp_ui::McpChatSession (POS: Chat UI session backed by the Chrome DevTools MCP mux owner model)
- dev_gate.contract::EvaluateIntent (POS: Dev Gate contract SSOT for Chrome MCP E2E orchestration)
- tests.support.e2e_runtime_guard::heartbeat_once (POS: LIVE Chrome E2E runtime guard)

[OUTPUT]
- AGENT_READY_JS / ENSURE_CHAT_SESSION_JS / TURN_JS / APPROVE_PARKED_JS / HOOK_RESYNC_JS / SUCCESS_STATE_JS / HYDRATE_JS / UNDO_BUTTON_JS
  / CLICK_CONFIRM_JS
- probe_changes_script() / open_popover_script() / expand_diff_script(): the scripts that name the scenario's file or diff lines
- evaluate() / poll_until_ready(): run a script and return its dict; run one until it reports ready

[POS]
Page scripts of the live revert and rewind flows. They hold the JavaScript that runs in the chat page (agent ready, turn state, Approve
presses, hydrate, undo popover and diff) and the helpers that run a script and poll it until it reports ready.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.e2e_runtime_guard import heartbeat_once  # noqa: E402

AGENT_READY_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  const debug = bridge?.debugProviderState?.() ?? {};
  return {
    ready: !!bridge?.handleSubmit && !!debug.selection,
    selection: debug.selection ?? null,
  };
})()"""

ENSURE_CHAT_SESSION_JS = """(() => {
  const bridge = window.__MYRM_E2E_CHAT__;
  if (!bridge?.ensureChatSession) return { ok: false, err: 'no ensureChatSession' };
  return bridge.ensureChatSession().then(() => ({ ok: true }));
})()"""

HOOK_RESYNC_JS = """(() => {
  window.__MYRM_REVERT_RESYNC__ = false;
  window.addEventListener('app_resync_required', () => {
    window.__MYRM_REVERT_RESYNC__ = true;
  }, { once: true });
  return { hooked: true };
})()"""

# The page announces a finished undo with app_resync_required, after the revert request has returned.
SUCCESS_STATE_JS = "(() => ({ ready: window.__MYRM_REVERT_RESYNC__ === true }))()"

HYDRATE_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  const msgs = (store?.messages || []).filter((m) => m.role === 'assistant');
  const msg = msgs[msgs.length - 1] || null;
  return {
    ready: !!msg,
    messageId: msg?.messageId ?? null,
    requestMessageId: msg?.requestMessageId ?? null,
    isRPrefix: typeof msg?.requestMessageId === 'string' && msg.requestMessageId.startsWith('r-'),
    count: (store?.messages || []).length,
  };
})()"""

# Shared by the scripts below: the newest assistant message, its undo button, the open popover, a sleep.
_HELPERS_JS = r"""
const lastAssistant = () => {
  const store = window.__myrmChatStore?.getState?.();
  const msgs = (store?.messages || []).filter((m) => m.role === 'assistant');
  return msgs[msgs.length - 1] || null;
};
const undoButton = (msg) => {
  if (!msg) return null;
  const markdown = document.querySelector(`[data-message-id="${msg.messageId}"]`);
  const scope = markdown?.closest('.flex.flex-col.space-y-2') ?? markdown?.parentElement;
  if (!scope) return null;
  return Array.from(scope.querySelectorAll('button[title]')).find((candidate) => (
    /Undo file changes|Undo \d+ file change|撤销文件变更|撤销 \d+ 个文件变更/i.test(candidate.getAttribute('title') || '')
  )) || null;
};
const popover = () => document.querySelector('[data-radix-popper-content-wrapper]');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
"""


def _script(body: str, *, is_async: bool = False) -> str:
    return f"({'async ' if is_async else ''}() => {{{_HELPERS_JS}{body}}})()"


UNDO_BUTTON_JS = _script("""
  const btn = undoButton(lastAssistant());
  return { ready: !!btn, err: btn ? null : 'revert-button-missing', title: btn?.getAttribute('title') ?? null };
""")

CLICK_CONFIRM_JS = _script(r"""
  const btn = Array.from((popover() || document).querySelectorAll('button')).find((el) => (
    /Confirm revert|确认撤销/i.test((el.textContent || '').trim())
  ));
  if (!btn) return { clicked: false };
  btn.click();
  return { clicked: true };
""")


# The turn as the page shows it: streaming or not, how many user messages, the reply so far.
TURN_JS = """(() => {
  const snap = window.__MYRM_E2E_CHAT__?.turnSnapshot?.() ?? {};
  return {
    chatId: snap.chatId,
    isStreaming: Boolean(snap.isStreaming),
    userCount: snap.userCount ?? 0,
    sample: String(snap.lastAssistantSample || '').slice(0, 600),
  };
})()"""

# Presses Approve on the card a run parked behind its HITL interrupt waits at, as a user does. Several parked calls share one dialog
# with an Approve All button, a lone call has its own Approve button; matching the whole label keeps the press off buttons that only
# mention approval. The card disables its buttons while the resume of an earlier press is in flight, so one card is never answered twice.
APPROVE_PARKED_JS = """(() => {
  const queueLen = Number(window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.().queueLen ?? 0);
  if (queueLen <= 0) return { approved: false, queueLen };
  const buttons = Array.from(document.querySelectorAll('button'));
  const labelled = (pattern) => buttons.find((btn) => !btn.disabled && pattern.test((btn.textContent || '').trim()));
  const approve = labelled(/^(Approve All|全部批准)$/) ?? labelled(/^(Approve|批准)$/);
  if (!approve) return { approved: false, queueLen };
  approve.click();
  return { approved: true, queueLen, label: (approve.textContent || '').trim() };
})()"""


def probe_changes_script(filename: str) -> str:
    """Asks the changes endpoint with the id the undo button uses (requestMessageId || messageId) and returns what it lists."""
    return _script(
        r"""
  const chatId = location.pathname.replace(/^\//, '');
  const msg = lastAssistant();
  if (!msg) return { ok: false, err: 'fixture-message-missing', chatId };
  const mid = msg.requestMessageId || msg.messageId;
  let last = { ok: false, status: 0, chatId, mid, items: [] };
  for (let attempt = 0; attempt < 12; attempt += 1) {
    const res = await fetch(`/api/v1/files/revert/changes/${chatId}/${mid}`);
    const body = await res.text();
    let items = [];
    try { items = JSON.parse(body); } catch (err) { items = []; }
    if (!Array.isArray(items)) items = [];
    const listed = items.map((item) => ({ path: item.path, operation: item.operation, revertible: item.revertible }));
    last = { ok: res.ok && listed.some((item) => String(item.path).endsWith(__FILE__)), status: res.status, chatId, mid, items: listed };
    if (last.ok) return last;
    await sleep(300);
  }
  return last;
""".replace("__FILE__", json.dumps(filename)),
        is_async=True,
    )


def open_popover_script(filename: str) -> str:
    """Opens the undo popover and waits for its confirm text, the file's row and the confirm button; reports the rows listed."""
    return _script(
        r"""
  const btn = undoButton(lastAssistant());
  if (!btn) return { ready: false, err: 'revert-button-missing' };
  btn.click();
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    const text = popover()?.textContent || '';
    if (/Undo these changes\?|撤销这些变更？/i.test(text) && text.includes(__FILE__) && /Confirm revert|确认撤销/i.test(text)) {
      return { ready: true, rows: popover().querySelectorAll('li').length, sample: text.slice(0, 400) };
    }
    await sleep(300);
  }
  return { ready: false, sample: (popover()?.textContent || document.body?.innerText || '').slice(0, 400) };
""".replace("__FILE__", json.dumps(filename)),
        is_async=True,
    )


def expand_diff_script(lines: Sequence[str]) -> str:
    """Opens the file's row once its diff has loaded and waits for the diff to show every line; the lines are not on the page before."""
    return _script(
        r"""
  const lines = __LINES__;
  const deadline = Date.now() + 45000;
  let opened = false;
  while (Date.now() < deadline) {
    const text = popover()?.textContent || '';
    if (opened && lines.every((line) => text.includes(line))) return { ready: true, sample: text.slice(0, 600) };
    const row = popover()?.querySelector('li button.cursor-pointer');
    if (!opened && row) {
      row.click();
      opened = true;
    }
    await sleep(300);
  }
  return { ready: false, opened, sample: (popover()?.textContent || '').slice(0, 600) };
""".replace("__LINES__", json.dumps(list(lines))),
        is_async=True,
    )


async def evaluate(
    chat: McpChatSession,
    script: str,
    *,
    intent: EvaluateIntent = EvaluateIntent.BRIDGE_POLL,
    recv_timeout: float | None = None,
) -> dict[str, object]:
    """Runs a page script and returns its result, which every script here makes a dict."""
    if recv_timeout is None:
        raw = await chat.evaluate(script, intent=intent)
    else:
        raw = await chat.evaluate(script, intent=intent, recv_timeout=recv_timeout)
    assert isinstance(raw, dict), f"page script returned {raw!r}"
    return raw


async def poll_until_ready(chat: McpChatSession, script: str, *, timeout_sec: float, what: str) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        heartbeat_once()
        last = await evaluate(chat, script)
        if last.get("ready") is True:
            return last
        await asyncio.sleep(1.0)
    raise AssertionError(f"{what} not reached: {last}")
