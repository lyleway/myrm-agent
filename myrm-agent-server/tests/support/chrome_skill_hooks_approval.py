"""The tool-approval card of a HITL-parked live turn, as the user meets it in the WebUI.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.chrome_skill_hooks_composer (POS: the page's own account of a turn)
- tests.support.chrome_skill_hooks_live_e2e (POS: SkillChat probe)
- tests.support.chrome_skill_hooks_observe (POS: stored chat, backend log)

[OUTPUT]
- wait_for_approval_card() / click_approve() / click_reject(): the tool-approval card of a HITL-parked run and its two buttons
- approve_cards_until_reply() / reject_cards_until_reply(): answer every card the run parks behind until its reply is stored
- wait_for_reply_without_card(): wait for the closing reply, whatever its wording, of a run that must never park behind a card
- describe_unanswered_resume(): failure text for an approved run that never answered

[POS]
Shared by the approval-card Chrome E2E files (tests/e2e/test_skill_hooks_live_chrome_e2e.py,
test_wiki_ingest_path_approval_chrome_e2e.py). Like the composer module, nothing here talks to the product API to
decide a card: the real Approve or Reject button is pressed, so the resume request is the one the UI builds.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, wait_for_state
from tests.support.chrome_skill_hooks_composer import describe_page
from tests.support.chrome_skill_hooks_live_e2e import SkillChat
from tests.support.chrome_skill_hooks_observe import (
    backend_log_since,
    completed_assistant_replies,
    completed_reply_containing,
    reply_ending_with,
    stored_messages,
    transcript_text,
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


def wait_for_reply_without_card(client: ChromeMcpClient, page: McpPage, probe: SkillChat, *, timeout_sec: float = 240.0) -> str:
    """Wait for the newest complete reply of a run that must never park behind an approval card; a card fails it at once.

    Only that the run ended counts, not the model's words: a run whose tool call was refused closes in whatever wording
    the model picks, and what the caller checks is that nothing in it asked for a card.
    """
    api_url = get_e2e_api_url()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        queued = client.evaluate(page, _QUEUE_LEN_JS, timeout_sec=15.0)
        assert queued == 0, "the run parked behind an approval card"
        replies = completed_assistant_replies(stored_messages(probe.chat_id, api_url))
        if replies:
            return replies[-1]
        time.sleep(2.0)
    pytest.fail(f"no assistant reply was marked complete within {timeout_sec}s: {transcript_text(probe.chat_id, api_url)[:1500]}")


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
