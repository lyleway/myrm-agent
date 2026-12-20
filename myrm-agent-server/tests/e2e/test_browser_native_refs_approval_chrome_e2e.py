"""Chrome LIVE E2E: the approval card of a live model's high-risk click names the element's native ref, and approving it removes that row.

Real business flow through the WebUI, no mocks and no API shortcut for the chat turn:

    user sends a task about a local lab page -> live model snapshots the page and acts on its elements by their native refs
    -> the click on one of three identical "Remove" buttons parks behind an approval: a toast offers "Review Now"
    -> the approval drawer's card names the target (role, name, ref) -> user presses Approve
    -> the click runs -> the page's own record shows that only the Beta row was removed
    -> the user opens the browser inspector and sees a picture of the page that the browser decodes.

The page's record, not the model's account, decides whether the ref reached the element the model meant. One approval is
enough: the resumed run continues in the browser session it was parked in, so the approved ref still names its element.
A second card means the session was lost and the model started the task again. When the run has ended, no approval of
the chat is left waiting for a decision. The inspector's picture passes the server's outbound event scrub on its way to the
page, so only the browser's own decoding of it shows that it arrived whole.

The second test reloads the page behind the card. The reloaded page has no memory of the turn it answers, and its chat
state is not the state the turn was sent with, yet the resume must still land in the parked session.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_browser_native_refs_approval_chrome_e2e.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import urllib.request
from functools import partial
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
    fetch_config_value,
    get_e2e_api_url,
    put_config_value,
    wait_e2e_backend_ready,
    wait_e2e_cdp_ready,
    wait_e2e_provider_ready,
)
from dev_gate.contract import EvaluateIntent  # noqa: E402
from e2e_live_flows._flow_base import FlowLogger  # noqa: E402
from e2e_live_flows.browser_takeover_live_gate import ENABLE_BROWSER_JS  # noqa: E402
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
SETTLE_TIMEOUT_SEC = 30.0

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

# The browser inspector opens from its toggle (pressed only while no picture is on screen, so a second tick never closes it
# again) and shows the last picture of the page the server published: what the user sees there is the browser's own decoding.
_INSPECTOR_PICTURE_JS = r"""(() => {
  const picture = () => document.querySelector('img[src^="data:image/jpeg;base64,"]');
  if (!picture()) document.querySelector('[data-testid="browser-inspector-toggle-button"]')?.click();
  const img = picture();
  return { shown: Boolean(img), decoded: Boolean(img?.complete && img.naturalWidth > 0), width: img?.naturalWidth ?? 0, height: img?.naturalHeight ?? 0 };
})()"""


def _pin_yolo_the_page_leaves_alone(api_url: str) -> None:
    """Pin YOLO through the snake_case flag the server reads, and leave the page's camelCase flag off.

    The server takes YOLO from either flag. With a non-HITL session preset the page turns its own flag off and writes the
    config back once its config sync is ready, which can land while the turn runs. The server finds the run parked at the
    approval by the config it was built with, so that write would make the resume build a new browser session.
    """
    ensure_e2e_yolo_mode(api_url=api_url)
    pinned = {
        **fetch_config_value("securityConfig", api_url=api_url),
        "yoloModeEnabled": False,
        "yoloModeEnabledAt": None,
        "yoloModeTimeout": None,
    }
    put_config_value("securityConfig", pinned, api_url=api_url)
    persisted = fetch_config_value("securityConfig", api_url=api_url)
    assert persisted.get("yolo_mode_enabled") is True and persisted.get("yoloModeEnabled") is False, persisted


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


async def _finished_reply(chat_id: str, api_url: str) -> str | None:
    """The reply once the turn has produced its final line; an error the turn stopped with skips or fails the test now."""
    reply, failure = await asyncio.to_thread(_newest_turn, chat_id, api_url)
    if FINAL_LINE.search(reply):
        return reply
    if failure:
        # An error ends the turn for good: provider or environment trouble skips, anything else fails, now.
        check_e2e_errors([{"type": "error", "error": failure}])
    return None


async def _card_on_screen(chat: McpChatSession) -> dict[str, object] | None:
    card = await chat.evaluate(_CARD_JS, intent=EvaluateIntent.SYNC_PROBE)
    return card if isinstance(card, dict) and card.get("ready") is True else None


async def _reload_the_page(chat: McpChatSession) -> None:
    """Reload the page as a user does: its stores start empty, so it no longer knows the turn it will answer."""
    await chat.cdp("Page.reload", recv_timeout=120.0)
    await chat.wait_shell_ready(timeout_sec=120.0, require_bridge=True)


async def _approve_cards_until_reply(
    chat: McpChatSession, chat_id: str, api_url: str, log: FlowLogger, *, reload_behind_the_card: bool
) -> tuple[list[str], str]:
    """The target-element line of the approval card the turn parked behind (opened from its toast, answered with Approve), and the reply.

    With ``reload_behind_the_card`` the page is reloaded the first time the card shows, and the card that comes back is the one answered.
    A second card fails the test at once: it means the resumed run lost the session its click was parked in.
    """
    cards: list[str] = []
    reloaded = not reload_behind_the_card
    deadline = time.monotonic() + TURN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if (reply := await _finished_reply(chat_id, api_url)) is not None:
            return cards, reply
        card = await _card_on_screen(chat)
        if card is not None:
            if not reloaded:
                reloaded = True
                log.emit("approval card on screen: reloading the page behind it")
                await _reload_the_page(chat)
                continue
            target = str(card.get("target") or "")
            assert not cards, (
                f"a second approval card appeared ({target!r}) after the first ({cards[0]!r}) was approved: "
                "the resumed run did not continue the click it was parked on"
            )
            cards.append(target)
            log.emit(f"approval card on screen: target={target!r} page_tail={str(card.get('text'))[-300:]!r}")
            clicked = await chat.evaluate(_APPROVE_JS, intent=EvaluateIntent.SYNC_PROBE)
            assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked
            # The card stays on screen while the resumed run streams: one approval is answered once, so wait until it goes.
            while time.monotonic() < deadline and await _card_on_screen(chat) is not None:
                if (reply := await _finished_reply(chat_id, api_url)) is not None:
                    return cards, reply
                await asyncio.sleep(1.0)
            continue
        # The toast lives for a few seconds: look for it on every tick, then give the drawer a moment to open.
        await chat.evaluate(_REVIEW_JS, intent=EvaluateIntent.SYNC_PROBE)
        await asyncio.sleep(1.0)
    raise AssertionError(f"the turn did not finish in {TURN_TIMEOUT_SEC:.0f}s after {len(cards)} approval card(s)")


def _waiting_approvals(chat_id: str, api_url: str) -> list[str]:
    """Ids of the chat's approvals that still wait for a decision."""
    request = urllib.request.Request(f"{api_url.rstrip('/')}/api/v1/approvals?limit=100", headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=15.0) as response:
        records = json.loads(response.read()).get("approvals", [])
    return [str(record["id"]) for record in records if record.get("chat_id") == chat_id and record.get("status") == "PENDING"]


async def _wait_until_no_approval_waits(chat_id: str, api_url: str) -> None:
    """The drawer resumes the run first and settles the approval's record when that run has ended; none may wait after that."""
    deadline = time.monotonic() + SETTLE_TIMEOUT_SEC
    waiting = await asyncio.to_thread(_waiting_approvals, chat_id, api_url)
    while waiting and time.monotonic() < deadline:
        await asyncio.sleep(1.0)
        waiting = await asyncio.to_thread(_waiting_approvals, chat_id, api_url)
    assert not waiting, f"approval(s) {waiting} still wait for a decision {SETTLE_TIMEOUT_SEC:.0f}s after the approved run ended"


async def _open_inspector_and_read_its_picture(chat: McpChatSession) -> dict[str, object]:
    """The user opens the browser inspector after the turn; the picture in it must be one the browser decodes."""
    deadline = time.monotonic() + SETTLE_TIMEOUT_SEC
    shown: object = None
    while time.monotonic() < deadline:
        shown = await chat.evaluate(_INSPECTOR_PICTURE_JS, intent=EvaluateIntent.SYNC_PROBE)
        if isinstance(shown, dict) and shown.get("decoded") is True:
            return shown
        await asyncio.sleep(1.0)
    raise AssertionError(f"the browser inspector shows no picture of the page that the browser decodes: {shown!r}")


async def run_native_refs_flow(
    chat: McpChatSession, *, log: FlowLogger, ledger: E2EResourceLedger, reload_behind_the_card: bool = False
) -> str:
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
        prompt = _task_prompt(lab.url)
        sent = await chat.send_message(prompt, prompt)
        chat_id = str(sent.get("started", {}).get("chatId") or sent.get("submit", {}).get("chatId") or "").strip()
        chat_id = chat_id or str((await chat.bridge_chat_id()) or "").strip()
        log.emit(f"send_message chat_id={chat_id}")
        assert chat_id

        cards, reply = await _approve_cards_until_reply(
            chat, chat_id, api_url, log, reload_behind_the_card=reload_behind_the_card
        )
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
        await _wait_until_no_approval_waits(chat_id, api_url)
        picture = await _open_inspector_and_read_its_picture(chat)
        print(f"E2E_INSPECTOR_PICTURE: {picture!r}", flush=True)
        return chat_id


async def _run_node(ledger: E2EResourceLedger, *, reload_behind_the_card: bool) -> None:
    if not wait_e2e_provider_ready():
        pytest.fail("Provider not ready: configure the model in the WebUI or .env.test")
    if not wait_e2e_cdp_ready(timeout_sec=45.0):
        pytest.fail("E2E Chrome CDP not ready: run ./myrm-dev ready --chrome")

    _pin_yolo_the_page_leaves_alone(get_e2e_api_url())
    ensure_e2e_memory_disabled()
    if not wait_e2e_backend_ready(timeout_sec=90.0):
        pytest.fail("Backend not healthy before the native refs approval acceptance")

    run_flow = partial(run_native_refs_flow, reload_behind_the_card=reload_behind_the_card)
    chat_id = await run_browser_takeover_live_session(ledger=ledger, run_flow=run_flow)
    assert chat_id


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
    await _run_node(e2e_resource_ledger, reload_behind_the_card=False)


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
async def test_approving_after_a_page_reload_still_removes_that_row_with_one_approval(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    await _run_node(e2e_resource_ledger, reload_behind_the_card=True)
