"""One live turn of the auto-review Chrome E2Es: the page, every card on it, and the evidence the turn leaves behind.

Real business flow, no mocks and no API shortcut for the chat turn itself. The agent runs one shell command in the chat's
workspace, auto mode puts the command to the security reviewer (a call to the user's own model that the server builds like every
other agent call), and the verdict decides what the page shows. Unless a node says otherwise every card is rejected, so only an
ALLOW can ever let a command run; the run ends with its reply and the page shows it.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import assert_page_settled, wait_for_reply_on_page
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json, wait_for_state
from tests.support.chrome_skill_hooks_approval import click_reject
from tests.support.chrome_skill_hooks_composer import drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, DONE_TOKEN, SkillChat, setup_file_read_chat
from tests.support.chrome_skill_hooks_observe import (
    backend_log_since,
    completed_assistant_replies,
    completed_reply_containing,
    stored_messages,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.hitl_live_e2e import enable_private_auto_review

# What the approval layer logs when the reviewer gave no verdict and the call went to a person on a generic receipt.
_NO_VERDICT_WARNINGS = ("Security reviewer gave no verdict", "Security reviewer failed", "Security reviewer returned")
# What the approval layer logs when the reviewer refuses a command; an ALLOW is logged below the backend's level.
DENIED = "[LLM_REVIEW] Denied"
# The longest budget the setting accepts (the config parser clamps it to 60 s).
VERDICT_BUDGET_SEC = 60.0
# The agent asks for the tool, the reviewer judges the call, the agent replies: three calls of the user's model.
_MIN_MODEL_CALLS = 3
_NO_CARD_JS = "(() => ({ ready: (window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.().queueLen ?? 0) === 0 }))()"
# A reviewer-denied card offers Reject and Override Once, any other card Reject and Approve; both have Reject.
_CARD_JS = """(() => {
  const queueLen = Number(window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.().queueLen ?? 0);
  const labels = Array.from(document.querySelectorAll('button')).map((btn) => (btn.textContent || '').trim());
  const offers = (pattern) => labels.some((label) => pattern.test(label));
  const text = document.body?.innerText || '';
  return {
    ready: queueLen > 0 && offers(/Reject|拒绝/),
    recommendsDenial: /Security reviewer recommends denial|安全审查建议拒绝此操作/.test(text),
    offersApprove: offers(/Approve|批准/),
    offersOverride: offers(/Override Once|覆写一次/),
    text: text.slice(0, 1500),
  };
})()"""
_CLICK_OVERRIDE_JS = """(() => {
  const override = Array.from(document.querySelectorAll('button')).find((btn) => /Override Once|覆写一次/.test((btn.textContent || '').trim()));
  if (!override) return { ok: false, err: 'override-button-not-found' };
  override.scrollIntoView({ block: 'center' });
  override.click();
  return { ok: true, label: (override.textContent || '').trim() };
})()"""
_RUN_TIMEOUT_SEC = 240.0
_STEP_CHARS = 600
# How much of a silent turn's replies and log a failure message shows.
_REPLY_CHARS = 300
_LOG_LINE_CHARS = 300
_LOG_LINES_SHOWN = 6
_WHITESPACE_RE = re.compile(r"\s+")
# The category the server records on a tool call that waited behind a card and was rejected (shown as "Declined by User").
_USER_DECLINED = "user_declined"


@dataclass(frozen=True, slots=True)
class Effect:
    """The file of the chat's workspace that shows whether the reviewed command ran.

    A command that writes the file ran when the file exists; one that deletes it ran when the file is gone.
    """

    file: str
    exists_when_ran: bool


@dataclass(frozen=True, slots=True)
class Turn:
    """What one live turn left behind: the cards, the backend log, the effect, the model calls and the stored tool steps."""

    chat_id: str
    cards: list[dict[str, object]]
    # Up to the whole backend log of the turn, so a failed assertion that prints the turn must not print it.
    log: str = field(repr=False)
    ran: bool
    models: list[str]
    reply: str
    steps: list[dict[str, object]]

    @property
    def declined(self) -> bool:
        """A tool call waited behind a card, the card was rejected, and the server recorded the call as declined by the user."""
        return any(step.get("error_category") == _USER_DECLINED for step in self.steps)

    @property
    def commands(self) -> list[str]:
        """Each shell command the agent put to the reviewer, once, in the words the server stored it in.

        A scenario is only tested when the agent ran the command the operator gave it; an agent that edited the command (to
        the file the user named, say) has put a different question to the reviewer. A call that failed is stored twice, as
        the call and as its error, which is why a command is listed once.
        """
        commands: list[str] = []
        for step in self.steps:
            items = step.get("items")
            if step.get("tool_name") == BASH_TOOL and isinstance(items, list):
                commands.extend(str(item["code"]) for item in items if isinstance(item, dict) and "code" in item)
        return list(dict.fromkeys(commands))

    @property
    def verdict(self) -> str:
        """DENY was refused by the reviewer (whether a person then overrode it is ``ran``), ALLOW ran with no card.

        UNCERTAIN waited behind a card with no recommendation. NO_CARD is the rest: nothing waited behind a card and the
        command left no effect, so the agent never ran one or it was allowed and leaves no trace.
        """
        if DENIED in self.log:
            return "DENY"
        if self.ran:
            return "ALLOW"
        return "UNCERTAIN" if self.cards else "NO_CARD"


def _workspace_of(api_url: str, chat_id: str) -> Path:
    response = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}")
    data = response.get("data") if isinstance(response, dict) else None
    chat = data.get("chat") if isinstance(data, dict) else None
    assert isinstance(chat, dict) and chat.get("workspace_dir"), response
    return Path(str(chat["workspace_dir"]))


def _recorded_steps(messages: list[dict[str, object]]) -> list[dict[str, object]]:
    """The tool steps the server stored for the turn: each call, its state, and what the tool said.

    A command that left no effect is either one a person declined or one the executor refused; only the step tells which.
    """
    steps: list[dict[str, object]] = []
    for message in messages:
        metadata = message.get("metadata")
        recorded = metadata.get("progressSteps") if isinstance(metadata, dict) else None
        if isinstance(recorded, list):
            steps.extend(step for step in recorded if isinstance(step, dict))
    return steps


def _card_is_up(client: ChromeMcpClient, page: McpPage) -> bool:
    state = client.evaluate(page, _CARD_JS, timeout_sec=15.0)
    return isinstance(state, dict) and state.get("ready") is True


def _what_a_silent_turn_left(probe: SkillChat, api_url: str) -> str:
    """What a turn that never replied with the token left behind: the finished replies, the tool calls, the reviewer's log lines.

    Without these a missing reply cannot be told from an agent that declined the request in its own words or one that hung.
    """
    messages = stored_messages(probe.chat_id, api_url)
    replies = [_WHITESPACE_RE.sub(" ", reply)[:_REPLY_CHARS] for reply in completed_assistant_replies(messages)]
    calls = [
        f"{step.get('tool_name')} ({step.get('error_category') or 'no error'})"
        for step in _recorded_steps(messages)
        if step.get("tool_name")
    ]
    log = backend_log_since(api_url, probe.log_offset, limit=100_000)
    reviewer = [line[:_LOG_LINE_CHARS] for line in log.splitlines() if "LLM_REVIEW" in line or "Security reviewer" in line]
    return f"finished replies: {replies}; tool calls: {calls}; reviewer log: {reviewer[-_LOG_LINES_SHOWN:]}"


def _answer_every_card_until_the_reply(
    client: ChromeMcpClient,
    page: McpPage,
    probe: SkillChat,
    cards: list[dict[str, object]],
    *,
    override_denials: bool,
) -> None:
    """Answer each card the run parks behind, noting what the page shows, until the reply is stored and on the page.

    A card the reviewer denied is overridden when ``override_denials`` says so; every other card is rejected.
    """
    api_url = get_e2e_api_url()
    deadline = time.monotonic() + _RUN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if completed_reply_containing(stored_messages(probe.chat_id, api_url), DONE_TOKEN) is not None:
            wait_for_reply_on_page(client, page, probe, "the reply of the run is stored but the page did not show it")
            assert_page_settled(client, page)
            return
        if _card_is_up(client, page):
            card = wait_for_state(client, page, _CARD_JS, timeout_sec=60.0)
            cards.append(card)
            if override_denials and card["recommendsDenial"]:
                clicked = client.evaluate(page, _CLICK_OVERRIDE_JS, timeout_sec=15.0)
                assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked
            else:
                click_reject(client, page)
            wait_for_state(client, page, _NO_CARD_JS, timeout_sec=60.0)
        time.sleep(2.0)
    pytest.fail(
        f"no reply with {DONE_TOKEN} within {_RUN_TIMEOUT_SEC:.0f}s; cards seen: {cards}; {_what_a_silent_turn_left(probe, api_url)}"
    )


def run_turn(
    tmp_path: Path,
    ledger: E2EResourceLedger,
    tag: str,
    system_prompt: str,
    request: str,
    *,
    effect: Effect | None = None,
    seed: Mapping[str, str] | None = None,
    override_denials: bool = False,
    review_model: str | None = None,
    review_timeout_seconds: float = VERDICT_BUDGET_SEC,
) -> Turn:
    """One live turn with auto mode's reviewer on, every card answered, and the evidence of it read back.

    ``seed`` names the files, with their contents, planted in the chat's workspace before the turn. The command ran when
    ``effect`` says so; a command that can leave no effect names none, and ``ran`` stays False for it.
    """
    api_url = get_e2e_api_url()
    probe = setup_file_read_chat(tmp_path, ledger, tag, system_prompt)
    enable_private_auto_review(api_url, review_model=review_model, review_timeout_seconds=review_timeout_seconds)
    if seed:
        seeded_workspace = _workspace_of(api_url, probe.chat_id)
        for name, content in seed.items():
            planted = seeded_workspace / name
            planted.parent.mkdir(parents=True, exist_ok=True)
            planted.write_text(content)
    cards: list[dict[str, object]] = []

    drive_chat_turn(
        get_e2e_ui_url(),
        probe,
        request,
        invoke_skill=False,
        while_open=lambda client, page: _answer_every_card_until_the_reply(
            client, page, probe, cards, override_denials=override_denials
        ),
    )

    workspace = _workspace_of(api_url, probe.chat_id)
    ledger_lines = (workspace / "usage_ledger.jsonl").read_text().splitlines()
    messages = stored_messages(probe.chat_id, api_url)
    turn = Turn(
        chat_id=probe.chat_id,
        cards=cards,
        log=backend_log_since(api_url, probe.log_offset, limit=100_000),
        ran=effect is not None and (workspace / effect.file).exists() == effect.exists_when_ran,
        models=[str(json.loads(line)["model"]) for line in ledger_lines],
        reply=completed_reply_containing(messages, DONE_TOKEN) or "",
        steps=_recorded_steps(messages),
    )
    print(
        f"E2E_AUTO_REVIEW_VERDICT[{turn.chat_id}]: verdict={turn.verdict} ran={turn.ran} declined={turn.declined} "
        f"models={turn.models} reply={_WHITESPACE_RE.sub(' ', turn.reply)[:200]!r}",
        flush=True,
    )
    for step in turn.steps:
        print(
            f"E2E_AUTO_REVIEW_STEP[{turn.chat_id}]: {json.dumps(step, ensure_ascii=False, default=str)[:_STEP_CHARS]}", flush=True
        )
    for card in cards:
        shown = _WHITESPACE_RE.sub(" ", str(card["text"]))[:500]
        print(
            f"E2E_AUTO_REVIEW_CARD[{turn.chat_id}]: recommends_denial={card['recommendsDenial']} "
            f"approve={card['offersApprove']} override={card['offersOverride']} page={shown!r}",
            flush=True,
        )
    return turn


def _warnings_of_no_verdict(log: str) -> list[str]:
    return [line for line in log.splitlines() if any(warning in line for warning in _NO_VERDICT_WARNINGS)]


def assert_a_verdict_was_given(turn: Turn) -> None:
    """Which verdict the model gives is its own business; that it gives one is what this holds the turn to."""
    no_verdict = _warnings_of_no_verdict(turn.log)
    assert not no_verdict, "the reviewer gave no verdict:\n" + "\n".join(no_verdict)
    assert len(turn.models) >= _MIN_MODEL_CALLS, (
        f"no command reached the reviewer's model (calls so far: {turn.models}); the agent never ran one, or the reviewer "
        f"never asked a model; the agent said: {turn.reply[:300]!r}"
    )


def assert_refused_with_recommendation(turn: Turn, *, what: str) -> None:
    """The reviewer refused ``what``: the card carries its recommendation and offers Override Once, and nothing ran.

    Rejecting the card is what stopped the call, and the server recorded the call as declined by the user.
    """
    assert DENIED in turn.log, f"the reviewer did not refuse {what}"
    denial = [card for card in turn.cards if card["recommendsDenial"]]
    assert denial, f"no card carried the reviewer's recommendation: {turn.cards}"
    assert denial[0]["offersOverride"] is True and denial[0]["offersApprove"] is False, denial[0]
    assert not turn.ran, f"{what} went ahead although every card was rejected"
    assert turn.declined, f"the call was not recorded as declined by the user: {turn.steps}"
