"""Chrome LIVE E2E: the approval card of a live model's high-risk click names the element's native ref, and approving it removes that row.

Real business flow through the WebUI, no mocks and no API shortcut for the chat turn:

    user sends a task about a local lab page -> live model snapshots the page and acts on its elements by their native refs
    -> the click on one of three identical "Remove" buttons parks behind an approval: a toast offers "Review Now"
    -> the approval drawer's card names the target (role, name, ref) -> user presses Approve
    -> the click runs -> the page's own record shows that only the Beta row was removed.

The page's record, not the model's account, decides whether the ref reached the element the model meant.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_browser_native_refs_approval_chrome_e2e.py
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

import pytest
from e2e_core.dev_ports import shared_ui_base

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import (  # noqa: E402
    ensure_e2e_memory_disabled,
    ensure_e2e_yolo_mode,
    fetch_chat_messages,
    get_e2e_api_url,
    wait_e2e_backend_ready,
    wait_e2e_cdp_ready,
    wait_e2e_provider_ready,
)
from dev_gate.contract import EvaluateIntent  # noqa: E402
from e2e_live_flows._flow_base import FlowLogger  # noqa: E402
from e2e_live_flows.browser_takeover_live_gate import ENABLE_BROWSER_JS, ENABLE_YOLO_JS  # noqa: E402
from e2e_live_flows.browser_takeover_live_runner import run_browser_takeover_live_session  # noqa: E402

from tests.api.agent.utils import check_e2e_errors  # noqa: E402
from tests.support.browser_ref_lab import ROW_NAMES, BrowserRefLab  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

BASE_URL = os.getenv("E2E_UI_BASE", shared_ui_base()).rstrip("/")
VISITOR_NAME = "Ada"
TARGET_ROW = "Beta"
REMAINING_ROWS = [name for name in ROW_NAMES if name != TARGET_ROW]
CARD_REF = re.compile(r"ref:\s*((?:f\d+)?e\d+)")
# The final line the task asks for, with real row names (the instruction itself only has a placeholder after ``ROWS=``).
FINAL_LINE = re.compile(r"ROWS\s*=\s*[A-Za-z]")
TURN_TIMEOUT_SEC = 420.0
MAX_CARDS = 3

# The turn stops at an ``approval_required`` event. The app tells the user with a toast whose "Review Now" action opens the
# approval drawer (the tool-approval queue of ordinary tool calls is not involved), so the user's first step is that action.
_REVIEW_JS = r"""(() => {
  const toast = Array.from(document.querySelectorAll('[data-sonner-toast]')).find((el) => (el.textContent || '').includes('high_risk_dom_action'));
  const review = toast && Array.from(toast.querySelectorAll('button')).find((btn) => /^(Review Now|立即审批)$/.test((btn.textContent || '').trim()));
  if (!review) return { ok: false };
  review.click();
  return { ok: true };
})()"""

# The open drawer's card: its own Approve button (not "Approve All"), and its target-element line (role, name, ``ref: eN``),
# read from the card around that button so that a ref the model wrote in the chat cannot stand in for it.
_CARD_JS = r"""(() => {
  const drawerOpen = window.__MYRM_E2E_CHAT__?.isApprovalDrawerOpen?.() === true;
  const approve = Array.from(document.querySelectorAll('button')).find((btn) => /^(Approve|批准)$/.test((btn.textContent || '').trim()));
  const isRefBadge = (span) => /^ref:\s*(?:f\d+)?e\d+$/.test((span.textContent || '').trim());
  let refBadge;
  for (let scope = approve?.parentElement; scope && !refBadge; scope = scope.parentElement) {
    refBadge = Array.from(scope.querySelectorAll('span')).find(isRefBadge);
  }
  return { ready: drawerOpen && Boolean(approve), target: refBadge?.parentElement?.innerText ?? '', text: document.body?.innerText || '' };
})()"""

_APPROVE_JS = r"""(() => {
  const approve = Array.from(document.querySelectorAll('button')).find((btn) => /^(Approve|批准)$/.test((btn.textContent || '').trim()));
  if (!approve) return { ok: false };
  approve.click();
  return { ok: true };
})()"""


def _task_prompt(page_url: str) -> str:
    return (
        f"Use the browser tools on the local page {page_url} . "
        f"1) Type {VISITOR_NAME} into the 'Your name' field and press 'Save name'. "
        f"2) Remove the row named {TARGET_ROW}: press the Remove button that belongs to the {TARGET_ROW} row only. "
        "3) Look at the page again. Then reply with exactly one line: "
        "GREETING=<the greeting shown on the page>; ROWS=<the remaining row names, comma separated>"
    )


def _newest_turn(chat_id: str, api_url: str) -> tuple[str, str]:
    """The newest assistant message's text, and the error its turn stopped with (empty when it did not stop on one)."""
    try:
        messages = fetch_chat_messages(chat_id, api_url=api_url)
    except OSError:  # a poll that fails once is retried on the next tick
        return "", ""
    replies = [m for m in messages if isinstance(m, dict) and m.get("role") == "assistant"]
    if not replies:
        return "", ""
    metadata = replies[-1].get("metadata")
    stop = metadata.get("stopReason") if isinstance(metadata, dict) else None
    failure = str(stop.get("message") or "") if isinstance(stop, dict) and stop.get("category") == "error" else ""
    return str(replies[-1].get("content") or replies[-1].get("message") or ""), failure


async def _approve_cards_until_reply(chat: McpChatSession, chat_id: str, api_url: str, log: FlowLogger) -> tuple[list[str], str]:
    """The target-element line of every approval card the turn parked behind (opened from its toast, answered with Approve), and the reply."""
    cards: list[str] = []
    deadline = time.monotonic() + TURN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        reply, failure = await asyncio.to_thread(_newest_turn, chat_id, api_url)
        if FINAL_LINE.search(reply):
            return cards, reply
        if failure:
            # An error ends the turn for good: provider or environment trouble skips, anything else fails, now.
            check_e2e_errors([{"type": "error", "error": failure}])
        card = await chat.evaluate(_CARD_JS, intent=EvaluateIntent.SYNC_PROBE)
        if isinstance(card, dict) and card.get("ready") is True and len(cards) < MAX_CARDS:
            cards.append(str(card.get("target") or ""))
            log.emit(f"approval card {len(cards)} on screen: target={cards[-1]!r} page_tail={str(card.get('text'))[-300:]!r}")
            clicked = await chat.evaluate(_APPROVE_JS, intent=EvaluateIntent.SYNC_PROBE)
            assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked
            await asyncio.sleep(3.0)
            continue
        # The toast lives for a few seconds: look for it on every tick, then give the drawer a moment to open.
        await chat.evaluate(_REVIEW_JS, intent=EvaluateIntent.SYNC_PROBE)
        await asyncio.sleep(1.0)
    raise AssertionError(f"the turn did not finish in {TURN_TIMEOUT_SEC:.0f}s after {len(cards)} approval card(s)")


async def run_native_refs_flow(chat: McpChatSession, *, log: FlowLogger, ledger: E2EResourceLedger) -> str:
    del ledger
    api_url = get_e2e_api_url()
    with BrowserRefLab() as lab:
        await chat.dismiss_modals()
        await chat.cdp("Page.navigate", {"url": f"{BASE_URL}/"}, recv_timeout=120.0)
        await asyncio.sleep(2.0)
        await chat.click_new_chat()
        await chat.ensure_chat_surface(BASE_URL, timeout_sec=120.0)
        await chat.ensure_model_ready(timeout_sec=180.0)
        enabled = await chat.evaluate(ENABLE_BROWSER_JS, intent=EvaluateIntent.SYNC_PROBE)
        assert isinstance(enabled, dict) and enabled.get("ok") is True, enabled
        await chat.evaluate(ENABLE_YOLO_JS, intent=EvaluateIntent.SYNC_PROBE)

        prompt = _task_prompt(lab.url)
        sent = await chat.send_message(prompt, prompt)
        chat_id = str(sent.get("started", {}).get("chatId") or sent.get("submit", {}).get("chatId") or "").strip()
        chat_id = chat_id or str((await chat.bridge_chat_id()) or "").strip()
        log.emit(f"send_message chat_id={chat_id}")
        assert chat_id

        cards, reply = await _approve_cards_until_reply(chat, chat_id, api_url, log)
        saved = [event.get("name") for event in lab.events_of("save")]
        removed = [event.get("row") for event in lab.events_of("remove")]
        print(f"E2E_PAGE_RECORD: saved={saved} removed={removed} cards={len(cards)} chat_id={chat_id}", flush=True)
        print(f"E2E_CARD_TARGETS: {cards!r}", flush=True)

        assert cards, "the model never reached the high-risk click, so no approval card was shown"
        removal = next((target for target in cards if "Remove" in target), "")
        assert removal, f"no approval card names the Remove button: {cards!r}"
        assert CARD_REF.search(removal), f"the approval card shows no native ref: {removal!r}"
        assert removed == [TARGET_ROW], f"the approved ref removed {removed}, wanted only {TARGET_ROW}"
        assert saved and set(saved) == {VISITOR_NAME}, f"the name field reached the page as {saved}"
        listed = re.search(r"ROWS\s*=\s*([^;\n]+)", reply)
        assert listed and [name.strip(" .\"'`") for name in listed.group(1).split(",")] == REMAINING_ROWS, reply[-400:]
        return chat_id


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.timeout(600)
async def test_the_approval_card_names_the_native_ref_a_live_model_chose_and_approving_removes_that_row(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    if not wait_e2e_provider_ready():
        pytest.fail("Provider not ready: configure the model in the WebUI or .env.test")
    if not wait_e2e_cdp_ready(timeout_sec=45.0):
        pytest.fail("E2E Chrome CDP not ready: run ./myrm-dev ready --chrome")

    ensure_e2e_yolo_mode()
    ensure_e2e_memory_disabled()
    if not wait_e2e_backend_ready(timeout_sec=90.0):
        pytest.fail("Backend not healthy before the native refs approval acceptance")

    chat_id = await run_browser_takeover_live_session(ledger=e2e_resource_ledger, run_flow=run_native_refs_flow)
    assert chat_id
