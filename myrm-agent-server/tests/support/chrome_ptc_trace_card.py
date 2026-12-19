"""A script's approval card as a user meets it: a folded line saying what the script calls, and the list behind it.

[INPUT]
- tests.api.agent.ptc_gates.mcp_server (POS: the stdio server whose tools only record their calls, and its name)
- tests.support.chrome_app_wording (POS: a locale's sentence with its plural slots filled)
- tests.support.chrome_chat_page_observe (POS: reload the open chat, wait until its card is back)
- tests.support.chrome_mcp_e2e (POS: page handles, urls, state polling)
- tests.support.chrome_mcp_server_flow (POS: stdio servers saved through the product's config API)
- tests.support.chrome_page_contrast (POS: the text contrast a page paints)
- tests.support.chrome_skill_hooks_composer / _live_e2e (POS: send a message in a chat as a user does, the chat's setup)
- tests.support.context_compaction_e2e (POS: the model's context window, the wording of a locale)
- tests.support.e2e_provider_seed (POS: the seeded model endpoints)

[OUTPUT]
- CALLED_IN_ORDER / SCRIPT: the script the model hands to the bash tool, and the tools it calls, riskiest first
- script_model: the scripted model that makes that one call
- run_card_turn: a chat whose agent holds the server only as functions of a script; sends the message and hands the open page over
- read_card / describe_card / check_card: what the page shows of the card, folded and then listed, a line saying it, and the checks on it

[POS]
The card is ``PtcTraceSummary``: ``[data-testid="ptc-trace"]`` (``data-state`` closed or open, ``data-risk``) with a summary line,
and, once opened, one ``ptc-trace-tool`` row per tool with its name, server, call count and risk badges. The server judges the
script; this module only reads what the page makes of it and holds that against the script it sent and the app's own wording.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from cdp_chat.support import wait_e2e_provider_ready

from tests.api.agent.ptc_gates import mcp_server
from tests.support.chrome_app_wording import worded
from tests.support.chrome_chat_page_observe import reload_the_chat, wait_for_card_of_open_chat
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json, wait_for_state
from tests.support.chrome_mcp_server_flow import persist_mcp_servers, stdio_config
from tests.support.chrome_page_contrast import CONTRAST_OF_JS, assert_legible
from tests.support.chrome_skill_hooks_composer import drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, DONE_TOKEN, SkillChat, setup_file_read_chat
from tests.support.context_compaction_e2e import declare_context_window, locale_text
from tests.support.e2e_provider_seed import seed_live_e2e_providers
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_tool_call_model import ScriptedToolCallModel

SERVER = mcp_server.SERVER_NAME

# Below 32,768 tokens the agent hands a server's tools to scripts only, whatever the server's size.
_SMALL_WINDOW_TOKENS = 16_000

# The payment comes last in the script, so a card that lists it first is sorting by risk, not echoing the script.
SCRIPT = f"""import asyncio
from skills.mcp_{SERVER}_skill import pay_invoice, read_note, write_note

async def main():
    print(await read_note(path='notes/a.txt'))
    print(await write_note(path='notes/b.txt', text='hello'))
    print(await pay_invoice(amount=7, currency='USD'))

asyncio.run(main())
"""

# What the card lists: the payment first, then the two tools without a risk by name; each is called once.
CALLED_IN_ORDER = ["pay invoice", "read note", "write note"]

_AGENT_BOUND_JS = """((agentId) => {
  const bound = window.__myrmChatStore?.getState?.()?.agentConfig?.agentId ?? null;
  return { ready: bound === agentId, bound };
})"""

_CARD_JS = r"""((open) => {
  const trace = document.querySelector('[data-testid="ptc-trace"]');
  if (!trace) return { ready: false, reason: 'trace_missing' };
  const contrastOf = __CONTRAST_OF__;
  const part = (root, id) => root.querySelector(`[data-testid="${id}"]`);
  const text = (el) => (el ? (el.textContent || '').trim() : null);
  const rect = (el) => el.getBoundingClientRect();
  const rows = Array.from(trace.querySelectorAll('[data-testid="ptc-trace-tool"]'));
  const spendBadge = trace.querySelector('button [title]');
  const list = trace.querySelector('ul[aria-label]');
  // The box that clips the card: the dialog's scrolling area, or the page itself when the card is not in one.
  const frame = trace.closest('[data-radix-scroll-area-viewport]') || document.documentElement;
  const inFrame = (el) => !!el && rect(el).left >= rect(frame).left - 0.5 && rect(el).right <= rect(frame).right + 0.5;
  // The page behind a dialog has buttons of its own; the card's decision buttons are the ones inside the card's dialog.
  const scope = trace.closest('[role="dialog"]') || document;
  const decision = (pattern) => Array.from(scope.querySelectorAll('button')).find((b) => pattern.test((b.textContent || '').trim()));
  const first = rows[0] || null;
  const read = {
    summary: part(trace, 'ptc-trace-summary'),
    badge: spendBadge,
    name: first && part(first, 'ptc-trace-tool-name'),
    server: first && part(first, 'ptc-trace-tool-server'),
    calls: first && part(first, 'ptc-trace-tool-calls'),
  };
  const contrast = {};
  for (const [name, el] of Object.entries(read)) if (el) contrast[name] = contrastOf(el);
  const listed = trace.getAttribute('data-state') === 'open' && rows.length > 0;
  return {
    ready: open ? listed : trace.getAttribute('data-state') === 'closed',
    lang: document.documentElement.lang,
    dark: document.documentElement.classList.contains('dark'),
    viewportWidth: window.innerWidth,
    state: trace.getAttribute('data-state'),
    risk: trace.getAttribute('data-risk'),
    summary: text(read.summary),
    triggerText: text(trace.querySelector('button')),
    listLabel: list ? list.getAttribute('aria-label') : null,
    rows: rows.map((row) => ({
      name: text(part(row, 'ptc-trace-tool-name')),
      server: text(part(row, 'ptc-trace-tool-server')),
      calls: text(part(row, 'ptc-trace-tool-calls')),
      badges: Array.from(row.querySelectorAll('[title]')).map(text),
    })),
    traceInFrame: inFrame(trace),
    boxes: { trace: [Math.round(rect(trace).left), Math.round(rect(trace).right)], frame: [Math.round(rect(frame).left), Math.round(rect(frame).right)] },
    sidewaysScroll: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
    clipped: rows
      .flatMap((row) => [row, ...row.querySelectorAll('p, [data-testid="ptc-trace-tool-calls"]')])
      .filter((el) => el.scrollWidth > el.clientWidth + 1)
      .map(text),
    approveInFrame: inFrame(decision(/Approve|批准/)),
    rejectInFrame: inFrame(decision(/Reject|拒绝/)),
    contrast,
  };
})"""
_CARD_JS = _CARD_JS.replace("__CONTRAST_OF__", CONTRAST_OF_JS)

_OPEN_JS = """(() => {
  const button = document.querySelector('[data-testid="ptc-trace"] button');
  if (!button) return { ok: false };
  button.click();
  return { ok: true };
})()"""


def script_model() -> ScriptedToolCallModel:
    """A model whose one call runs ``SCRIPT`` with the bash tool and whose answer, once the tool has answered, is the done token."""
    call: dict[str, object] = {"command": SCRIPT, "reason": "Read a note, write a note and pay the invoice."}
    return ScriptedToolCallModel(BASH_TOOL, call, answer=lambda _tool_text: DONE_TOKEN)


@dataclass(frozen=True, slots=True)
class CardChat:
    chat: SkillChat
    call_log: Path
    """The file the server's tools append to: empty while no call of the script has got through."""

    @property
    def calls_made(self) -> list[str]:
        return self.call_log.read_text(encoding="utf-8").splitlines() if self.call_log.exists() else []


def run_card_turn(
    tmp_path: Path,
    ledger: E2EResourceLedger,
    prefix: str,
    watch: Callable[[ChromeMcpClient, McpPage, SkillChat, str], None],
) -> CardChat:
    """A chat whose agent holds the books server only as functions of a script; send one message and hand the open page to ``watch``.

    ``watch`` gets the browser client, the page, the chat and the chat's address, with the run parked behind the card. Run it
    inside ``script_model()`` so the seeded model is the scripted one.
    """
    api_url = get_e2e_api_url()
    chat = setup_file_read_chat(tmp_path, ledger, prefix, "You run the script the user asks for.", tools=("code_execute",))
    call_log = tmp_path / f"{uuid.uuid4().hex[:8]}_books_calls.log"
    persist_mcp_servers(api_url, [stdio_config(SERVER, Path(mcp_server.__file__), str(call_log))])
    bound = http_json("PUT", f"{api_url}/api/v1/user-agents/{chat.agent_id}", body={"mcp_ids": [SERVER]})
    assert isinstance(bound, dict) and bound.get("success") is not False, bound
    declare_context_window(api_url, seed_live_e2e_providers(api_url), _SMALL_WINDOW_TOKENS)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider not ready: verify the scripted model endpoint")
    chat_url = f"{get_e2e_ui_url().rstrip('/')}{chat.ui_path}"

    def agent_reached_the_page(client: ChromeMcpClient, page: McpPage) -> None:
        applied = wait_for_state(
            client, page, f"({_AGENT_BOUND_JS})({json.dumps(chat.agent_id)})", timeout_sec=90.0, page_url=chat_url
        )
        assert applied.get("ready") is True, applied

    drive_chat_turn(
        get_e2e_ui_url(),
        chat,
        "Run the notes script.",
        invoke_skill=False,
        before_send=agent_reached_the_page,
        while_open=lambda client, page: watch(client, page, chat, chat_url),
    )
    return CardChat(chat, call_log)


def read_card(
    client: ChromeMcpClient, page: McpPage, chat: SkillChat, chat_url: str
) -> tuple[dict[str, object], dict[str, object]]:
    """Reload the chat in the look already stored, wait for its card, and read it folded, then opened by pressing its line."""
    reload_the_chat(client, page, chat_url)
    wait_for_card_of_open_chat(client, page, chat.chat_id)
    folded = wait_for_state(client, page, f"({_CARD_JS})(false)", timeout_sec=90.0, page_url=chat_url)
    opened = client.evaluate(page, _OPEN_JS, timeout_sec=15.0)
    assert isinstance(opened, dict) and opened.get("ok") is True, "the card has no line to press to open its list"
    return folded, wait_for_state(client, page, f"({_CARD_JS})(true)", timeout_sec=30.0, page_url=chat_url)


def describe_card(folded: Mapping[str, object], listed: Mapping[str, object]) -> str:
    """One line of what the page showed: the width, the card's risk, its folded line, each listed tool and the contrast of its text."""
    rows = listed["rows"]
    assert isinstance(rows, list), listed
    shown = [(row["name"], row["calls"], row["badges"]) for row in rows]
    return (
        f"width={folded['viewportWidth']} risk={folded['risk']} summary={folded['summary']!r} rows={shown} "
        f"contrast_folded={folded['contrast']} contrast_listed={listed['contrast']}"
    )


def check_card(folded: Mapping[str, object], listed: Mapping[str, object], *, locale: str, theme: str) -> None:
    """What a user sees of the card equals the script that was sent, in the app language, laid out and legible."""
    where = f"{locale}, {theme}, {folded['viewportWidth']}px"
    summary = worded(
        locale_text(locale, "toolApproval", "ptcTrace", "summary"), tools=len(CALLED_IN_ORDER), calls=len(CALLED_IN_ORDER)
    )
    spend_label = locale_text(locale, "toolApproval", "ptc", "spendLabel")
    one_call = worded(locale_text(locale, "toolApproval", "ptcTrace", "callCount"), count=1)

    for facts in (folded, listed):
        assert str(facts["lang"]).startswith(locale), f"{where}: the page is in {facts['lang']!r}"
        assert facts["dark"] is (theme == "dark"), f"{where}: the theme is not applied"
        assert facts["risk"] == "spend", f"{where}: a script that pays must say so on the card, got {facts['risk']!r}"
        assert facts["summary"] == summary, f"{where}: summary {facts['summary']!r}, expected {summary!r}"
        assert spend_label in str(facts["triggerText"]), (
            f"{where}: the folded line does not flag the payment: {facts['triggerText']!r}"
        )
        assert facts["traceInFrame"] is True, f"{where}: the overview is wider than its frame: {facts['boxes']}"
        assert facts["sidewaysScroll"] is False, f"{where}: the page scrolls sideways"
        assert facts["clipped"] == [], f"{where}: text is cut off: {facts['clipped']}"
        assert facts["approveInFrame"] is True and facts["rejectInFrame"] is True, (
            f"{where}: a decision button is outside the frame that clips the card: {facts['boxes']}"
        )
        assert_legible(facts["contrast"], where=where)

    assert folded["state"] == "closed" and folded["rows"] == [], (
        f"{where}: the list is open before anyone asked: {folded['rows']}"
    )
    assert listed["state"] == "open", f"{where}: the list did not open"
    assert listed["listLabel"] == locale_text(locale, "toolApproval", "ptcTrace", "label"), (
        f"{where}: list label {listed['listLabel']!r}"
    )
    rows = listed["rows"]
    assert isinstance(rows, list)
    assert [row["name"] for row in rows] == CALLED_IN_ORDER, f"{where}: tools are not listed riskiest first: {rows}"
    for row in rows:
        assert row["server"] == f"· {SERVER}", f"{where}: {row}"
        assert row["calls"] == one_call, f"{where}: {row}"
    flagged = [row["name"] for row in rows if any(spend_label in str(badge) for badge in row["badges"])]
    assert flagged == ["pay invoice"], f"{where}: the payment badge is on {flagged}"
