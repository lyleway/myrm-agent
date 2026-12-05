"""Chrome LIVE E2E: the approval a user gives for the rest of a chat ends with the chat's conversation.

Real business flow, no API shortcut for the turn or for the decisions:

    user asks for a command that needs approval -> the live model calls the bash tool -> the run parks behind the card
    -> user presses Always Allow and confirms the dialog as it opens (a grant for this chat's session only) -> the command runs
    -> the grants list names the grant
    clear:   user presses the composer's Focus mode button and confirms -> the chat's history is cleared
             -> the grant is gone, and the same request parks behind a card again
    forever: user deletes the chat from the sidebar, then Delete Forever in the trash -> the grant is gone
    empty:   user deletes the chat from the sidebar, then Empty Trash in the trash panel -> the grant is gone

A grant is recorded under the session key of the chat the run belongs to, so the key its teardown clears it under has to be that one.

Formal run (one node per launch)::

    MYRM_E2E_LANE=LIVE_AGENT ./myrm-dev test --detach -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_session_grant_ends_live_chrome_e2e.py::<node>
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tests.support.chrome_allowlist_live_e2e import (
    _APPROVAL_VISIBLE_JS,
    _CLICK_ALLOW_ALWAYS_JS,
    _CONFIRM_ALLOW_ALWAYS_DIALOG_JS,
)
from tests.support.chrome_approval_turn import SHORT_ANSWER, bash_request, run_one_turn
from tests.support.chrome_chat_trash import (
    SeededChat,
    act_on_trashed_chat,
    chat_is_gone,
    empty_trash_from_panel,
    open_trash_panel,
    soft_delete_from_sidebar,
    titled_in_trash,
)
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, http_json, wait_for_state
from tests.support.chrome_skill_hooks_approval import reject_cards_until_reply, wait_for_approval_card
from tests.support.chrome_skill_hooks_composer import send_composer_text
from tests.support.chrome_skill_hooks_live_e2e import DONE_TOKEN, SkillChat
from tests.support.chrome_skill_hooks_observe import stored_messages, wait_completed_assistant_reply_containing
from tests.support.e2e_runtime_guard import E2EResourceLedger

_CARD_WAIT_SECONDS = 240.0
_REPLY_WAIT_SECONDS = 120.0
_UI_STEP_SECONDS = 60.0
_ENDED_WAIT_SECONDS = 30.0
_POLL_SECONDS = 1.0
# The owner every approval of a chat of the WebUI is recorded for.
_GRANT_OWNER = "sandbox"

# The dialog the Always Allow button opens, confirmed with what it offers by default (this chat's session).
_CLICK_ALWAYS_ALLOW_WHEN_OFFERED_JS = (
    f"(() => {{ const r = ({_CLICK_ALLOW_ALWAYS_JS}); return {{ ...r, ready: r.ok === true }}; }})()"
)
_CONFIRM_GRANT_WHEN_OFFERED_JS = (
    f"(() => {{ const r = ({_CONFIRM_ALLOW_ALWAYS_DIALOG_JS}); return {{ ...r, ready: r.ok === true }}; }})()"
)

# The composer's own Focus mode button (English or Chinese label), then the confirmation dialog's Clear History.
_OPEN_FOCUS_FLUSH_JS = """(() => {
  const trigger = Array.from(document.querySelectorAll('button[aria-label]'))
    .find((b) => /^(Focus mode|专注模式)$/.test(b.getAttribute('aria-label') ?? '') && !b.disabled);
  if (!trigger) return { ready: false };
  trigger.click();
  return { ready: true };
})()"""
_CONFIRM_FOCUS_FLUSH_JS = """(() => {
  const dialog = document.querySelector('[role="alertdialog"]');
  const confirm = dialog && Array.from(dialog.querySelectorAll('button'))
    .find((b) => /^(Clear History|清除历史)$/.test((b.textContent || '').trim()));
  if (!confirm) return { ready: false };
  confirm.click();
  return { ready: true };
})()"""


def _grants_since(api_base: str, started_at: float) -> list[dict[str, object]]:
    """The active grants recorded after ``started_at``. The list carries no chat or session, and the test's runtime is its own."""
    payload = http_json("GET", f"{api_base}/api/v1/approvals/grants?user_id={_GRANT_OWNER}")
    assert isinstance(payload, dict), payload
    return [
        grant
        for grant in payload.get("grants", [])
        if isinstance(grant, dict) and isinstance(created := grant.get("created_at"), int | float) and created >= started_at
    ]


def _wait_for_grants(api_base: str, started_at: float, *, count: int, timeout_sec: float) -> list[dict[str, object]]:
    deadline = time.monotonic() + timeout_sec
    grants = _grants_since(api_base, started_at)
    while len(grants) != count and time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)
        grants = _grants_since(api_base, started_at)
    assert len(grants) == count, f"expected {count} grant(s) within {timeout_sec}s, found {grants!r}"
    return grants


def _grant_for_the_chat(api_base: str, client: ChromeMcpClient, page: McpPage, probe: SkillChat) -> float:
    """Answer the run's approval card with Always Allow for the chat's session; returns the time before the grant existed."""
    started_at = time.time()
    wait_for_state(client, page, _APPROVAL_VISIBLE_JS, timeout_sec=_CARD_WAIT_SECONDS)
    wait_for_state(client, page, _CLICK_ALWAYS_ALLOW_WHEN_OFFERED_JS, timeout_sec=_UI_STEP_SECONDS)
    wait_for_state(client, page, _CONFIRM_GRANT_WHEN_OFFERED_JS, timeout_sec=_UI_STEP_SECONDS)
    wait_completed_assistant_reply_containing(probe.chat_id, api_base, DONE_TOKEN, timeout_sec=_REPLY_WAIT_SECONDS)
    granted = _wait_for_grants(api_base, started_at, count=1, timeout_sec=_UI_STEP_SECONDS)
    print(f"E2E_SESSION_GRANT_BEFORE_END: {granted}", flush=True)
    return started_at


def _grant_then_trash(
    api_base: str, client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str
) -> tuple[float, SeededChat]:
    """Grant for the chat's session, then Delete it from the sidebar; returns the time before the grant and the trashed chat."""
    started_at = _grant_for_the_chat(api_base, client, page, probe)
    chat = SeededChat(chat_id=probe.chat_id, title="", pins=(), bookmark_label="")
    soft_delete_from_sidebar(client, page, chat_url, chat)
    return started_at, titled_in_trash(api_base, chat, timeout_sec=_UI_STEP_SECONDS)


def _wait_until_history_is_empty(probe: SkillChat, api_base: str) -> None:
    deadline = time.monotonic() + _ENDED_WAIT_SECONDS
    while stored_messages(probe.chat_id, api_base):
        assert time.monotonic() < deadline, f"the chat still holds messages {_ENDED_WAIT_SECONDS}s after Clear History"
        time.sleep(_POLL_SECONDS)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_session_grant_ends_when_the_user_clears_the_chat_history(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()

    def grant_then_clear_the_history(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        started_at = _grant_for_the_chat(api_base, client, page, probe)

        wait_for_state(client, page, _OPEN_FOCUS_FLUSH_JS, timeout_sec=_UI_STEP_SECONDS)
        wait_for_state(client, page, _CONFIRM_FOCUS_FLUSH_JS, timeout_sec=_UI_STEP_SECONDS)
        _wait_until_history_is_empty(probe, api_base)

        _wait_for_grants(api_base, started_at, count=0, timeout_sec=_ENDED_WAIT_SECONDS)

        # What the user meets next: the same request asks again, and the user declines it.
        send_composer_text(client, page, bash_request(SHORT_ANSWER))
        wait_for_approval_card(client, page, timeout_sec=_CARD_WAIT_SECONDS)
        reject_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=_CARD_WAIT_SECONDS, tolerate_closing_note=True)

    run_one_turn(tmp_path, e2e_resource_ledger, "grantflush", bash_request(SHORT_ANSWER), grant_then_clear_the_history)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_session_grant_ends_when_the_user_deletes_the_chat_forever(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_base = get_e2e_api_url()

    def grant_then_delete_forever(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        started_at, chat = _grant_then_trash(api_base, client, page, probe, chat_url)
        open_trash_panel(client, page, chat_url)
        act_on_trashed_chat(client, page, chat_url, chat, forever=True)

        assert chat_is_gone(api_base, probe.chat_id), "Delete Forever left the chat behind"
        _wait_for_grants(api_base, started_at, count=0, timeout_sec=_ENDED_WAIT_SECONDS)

    run_one_turn(tmp_path, e2e_resource_ledger, "grantforever", bash_request(SHORT_ANSWER), grant_then_delete_forever)


# Empty Trash disposes of every trashed chat of the backend, so it only runs against a backend of its own.
@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_session_grant_ends_when_the_user_empties_the_trash(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    api_base = get_e2e_api_url()

    def grant_then_empty_the_trash(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        started_at, _ = _grant_then_trash(api_base, client, page, probe, chat_url)
        open_trash_panel(client, page, chat_url)
        empty_trash_from_panel(client, page, chat_url)

        assert chat_is_gone(api_base, probe.chat_id), "Empty Trash left the chat behind"
        _wait_for_grants(api_base, started_at, count=0, timeout_sec=_ENDED_WAIT_SECONDS)

    run_one_turn(tmp_path, e2e_resource_ledger, "grantempty", bash_request(SHORT_ANSWER), grant_then_empty_the_trash)
