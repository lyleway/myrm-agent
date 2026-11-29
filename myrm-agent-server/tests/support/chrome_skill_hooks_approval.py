"""The cards a HITL-parked live turn waits behind (tool approval and plan), as the user meets them in the WebUI.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.chrome_skill_hooks_composer (POS: the page's own account of a turn)
- tests.support.chrome_skill_hooks_live_e2e (POS: SkillChat probe)
- tests.support.chrome_skill_hooks_observe (POS: stored chat, backend log)

[OUTPUT]
- wait_for_approval_card() / click_approve() / click_reject(): the tool-approval card of a HITL-parked run and its two buttons
- wait_for_plan_card() / click_approve_plan() / wait_until_plan_answered(): the plan card of a run parked on its first plan and its approve button
- approve_cards_until_reply() / reject_cards_until_reply(): answer every card the run parks behind until its reply is stored
- wait_for_reply_without_card(): wait for the reply of a run that must never park behind a card
- describe_unanswered_resume(): failure text for an approved run that never answered

[POS]
Shared by the approval-card Chrome E2E files (tests/e2e/test_skill_hooks_live_chrome_e2e.py,
test_wiki_ingest_path_approval_chrome_e2e.py). Like the composer module, nothing here talks to the product API to
decide a card: the real Approve, Reject or Approve Plan button is pressed, so the resume request is the one the UI builds.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, wait_for_state
from tests.support.chrome_skill_hooks_composer import describe_page
from tests.support.chrome_skill_hooks_live_e2e import SkillChat
from tests.support.chrome_skill_hooks_observe import (
    backend_log_since,
    completed_reply_containing,
    reply_ending_with,
    stored_messages,
    wait_assistant_reply_ending_with,
    wait_completed_assistant_reply_containing,
)

_APPROVAL_VISIBLE_JS = """(() => {
  const snap = window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.() ?? {};
  const queueLen = Number(snap.queueLen ?? 0);
  const buttons = Array.from(document.querySelectorAll('button'));
  const hasApprove = buttons.some((btn) => /Approve|批准/.test((btn.textContent || '').trim()));
  const text = document.body?.innerText || '';
  return { ready: hasApprove && queueLen > 0, queueLen, hasApprove, sample: text.slice(0, 600) };
})()"""

_CLICK_APPROVE_JS = """(() => {
  const buttons = Array.from(document.querySelectorAll('button'));
  const approve = buttons.find((btn) => /Approve|批准/.test((btn.textContent || '').trim()));
  if (!approve) return { ok: false, err: 'approve-button-not-found' };
  approve.scrollIntoView({ block: 'center' });
  approve.click();
  return { ok: true, label: (approve.textContent || '').trim() };
})()"""

_CLICK_REJECT_JS = """(() => {
  const buttons = Array.from(document.querySelectorAll('button'));
  const reject = buttons.find((btn) => /Reject|拒绝/.test((btn.textContent || '').trim()));
  if (!reject) return { ok: false, err: 'reject-button-not-found' };
  reject.scrollIntoView({ block: 'center' });
  reject.click();
  return { ok: true, label: (reject.textContent || '').trim() };
})()"""

_QUEUE_LEN_JS = "(window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.().queueLen ?? 0)"

# The plan card has its own buttons (Skip Review, Save Changes, Approve Plan); its approve button is the one that can be
# pressed while the card waits for the answer, and the card loses its test id once the plan is answered.
_PLAN_CARD_JS = """(() => {
  const card = document.querySelector('[data-testid="dynamic-workflow-plan-card"]');
  const approve = Array.from(card?.querySelectorAll('button') ?? []).find((btn) => /Approve Plan|批准计划/.test((btn.textContent || '').trim()));
  return { ready: Boolean(approve) && !approve.disabled, waiting: Boolean(card), sample: (card?.innerText ?? '').slice(0, 400) };
})()"""

_CLICK_APPROVE_PLAN_JS = """(() => {
  const card = document.querySelector('[data-testid="dynamic-workflow-plan-card"]');
  const approve = Array.from(card?.querySelectorAll('button') ?? []).find((btn) => /Approve Plan|批准计划/.test((btn.textContent || '').trim()));
  if (!approve || approve.disabled) return { ok: false, err: 'plan-approve-button-not-found' };
  approve.scrollIntoView({ block: 'center' });
  approve.click();
  return { ok: true, label: (approve.textContent || '').trim() };
})()"""

_PLAN_ANSWERED_JS = """(() => ({ ready: !document.querySelector('[data-testid="dynamic-workflow-plan-card"]') }))()"""

# Cards a single turn may ask the user to decide: the model's first command and a retry or two of it.
_APPROVAL_CLICK_BUDGET = 3


def wait_for_approval_card(client: ChromeMcpClient, page: McpPage, *, timeout_sec: float = 240.0) -> dict[str, object]:
    """Block until the tool-approval card is on screen (the run is parked at its HITL interrupt)."""
    return wait_for_state(client, page, _APPROVAL_VISIBLE_JS, timeout_sec=timeout_sec)


def click_approve(client: ChromeMcpClient, page: McpPage) -> None:
    """Press Approve on the tool-approval card, as the user would."""
    clicked = client.evaluate(page, _CLICK_APPROVE_JS, timeout_sec=15.0)
    assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked


def click_reject(client: ChromeMcpClient, page: McpPage) -> None:
    """Press Reject on the tool-approval card, as the user would."""
    clicked = client.evaluate(page, _CLICK_REJECT_JS, timeout_sec=15.0)
    assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked


def wait_for_plan_card(client: ChromeMcpClient, page: McpPage, *, timeout_sec: float = 240.0) -> dict[str, object]:
    """Block until the plan card is on screen with an approve button that can be pressed (the run is parked on its first plan)."""
    return wait_for_state(client, page, _PLAN_CARD_JS, timeout_sec=timeout_sec)


def click_approve_plan(client: ChromeMcpClient, page: McpPage) -> None:
    """Press Approve Plan on the plan card, as the user would."""
    clicked = client.evaluate(page, _CLICK_APPROVE_PLAN_JS, timeout_sec=15.0)
    assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked


def wait_until_plan_answered(client: ChromeMcpClient, page: McpPage, *, timeout_sec: float = 240.0) -> dict[str, object]:
    """Block until the plan card no longer waits for an answer: the resumed run has streamed to its next stop."""
    return wait_for_state(client, page, _PLAN_ANSWERED_JS, timeout_sec=timeout_sec)


def _wait_until_card_consumed(client: ChromeMcpClient, page: McpPage, *, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        card = client.evaluate(page, _APPROVAL_VISIBLE_JS, timeout_sec=15.0)
        if isinstance(card, dict) and card.get("ready") is not True:
            return True
        time.sleep(1.0)
    return False


def _answer_cards_until_reply(
    client: ChromeMcpClient,
    page: McpPage,
    probe: SkillChat,
    token: str,
    *,
    answer: Callable[[ChromeMcpClient, McpPage], None],
    verb: str,
    timeout_sec: float,
    tolerate_closing_note: bool,
) -> str:
    api_url = get_e2e_api_url()
    find_reply = completed_reply_containing if tolerate_closing_note else reply_ending_with
    deadline = time.monotonic() + timeout_sec
    clicks = 0
    while time.monotonic() < deadline:
        reply = find_reply(stored_messages(probe.chat_id, api_url), token)
        if reply is not None:
            print(f"E2E_ASSISTANT_REPLY[{probe.chat_id}] after {clicks} {verb} click(s): {reply[:400]}", flush=True)
            return reply
        card = client.evaluate(page, _APPROVAL_VISIBLE_JS, timeout_sec=15.0)
        if isinstance(card, dict) and card.get("ready") is True and clicks < _APPROVAL_CLICK_BUDGET:
            clicks += 1
            print(f"E2E_{verb.upper()}_CLICK: n={clicks} page={str(card.get('sample'))[:200]!r}", flush=True)
            answer(client, page)
            _wait_until_card_consumed(client, page, timeout_sec=60.0)
            continue
        time.sleep(2.0)
    wait_for_reply = wait_completed_assistant_reply_containing if tolerate_closing_note else wait_assistant_reply_ending_with
    return wait_for_reply(probe.chat_id, api_url, token, timeout_sec=1.0)


def approve_cards_until_reply(
    client: ChromeMcpClient,
    page: McpPage,
    probe: SkillChat,
    token: str,
    *,
    timeout_sec: float = 240.0,
    tolerate_closing_note: bool = False,
) -> str:
    """Approve every tool-approval card the run parks behind until the reply ending with ``token`` is stored.

    A model that retries a command the executor refused (for instance one chained with ``;``) parks behind a new
    card, and a user approves that one too. Each click is logged, so a turn that needed more than one is visible.

    With ``tolerate_closing_note`` the reply may carry words after the token (a model that explains why the command
    was refused does): any completed assistant turn containing the token ends the wait.
    """
    return _answer_cards_until_reply(
        client,
        page,
        probe,
        token,
        answer=click_approve,
        verb="approve",
        timeout_sec=timeout_sec,
        tolerate_closing_note=tolerate_closing_note,
    )


def reject_cards_until_reply(
    client: ChromeMcpClient,
    page: McpPage,
    probe: SkillChat,
    token: str,
    *,
    timeout_sec: float = 240.0,
    tolerate_closing_note: bool = False,
) -> str:
    """Reject every tool-approval card the run parks behind until the reply ending with ``token`` is stored.

    A model told its call was refused may call the tool again and park behind a new card; a user who declines
    declines that one too. The parameters are those of ``approve_cards_until_reply``.
    """
    return _answer_cards_until_reply(
        client,
        page,
        probe,
        token,
        answer=click_reject,
        verb="reject",
        timeout_sec=timeout_sec,
        tolerate_closing_note=tolerate_closing_note,
    )


def wait_for_reply_without_card(
    client: ChromeMcpClient, page: McpPage, probe: SkillChat, token: str, *, timeout_sec: float = 240.0
) -> str:
    """Wait for the reply containing ``token`` of a run that must never park behind an approval card; a card fails it at once."""
    api_url = get_e2e_api_url()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        queued = client.evaluate(page, _QUEUE_LEN_JS, timeout_sec=15.0)
        assert queued == 0, "the run parked behind an approval card"
        reply = completed_reply_containing(stored_messages(probe.chat_id, api_url), token)
        if reply is not None:
            return reply
        time.sleep(2.0)
    return wait_completed_assistant_reply_containing(probe.chat_id, api_url, token, timeout_sec=1.0)


def describe_unanswered_resume(
    failure: BaseException,
    client: ChromeMcpClient,
    page: McpPage,
    probe: SkillChat,
    *,
    log_offset: int,
) -> str:
    """Failure text for an approved run that never answered: the hooks' files, the page's view, the server's log."""
    session = probe.out / "session_payload.json"
    session_text = session.read_text(encoding="utf-8")[:300] if session.exists() else None
    return (
        f"{failure}\n"
        f"hook files after approve: {sorted(path.name for path in probe.out.iterdir())}; session payload: {session_text}\n"
        f"{describe_page(client, page)}\n"
        f"--- backend log since approve ---\n{backend_log_since(get_e2e_api_url(), log_offset)}"
    )
