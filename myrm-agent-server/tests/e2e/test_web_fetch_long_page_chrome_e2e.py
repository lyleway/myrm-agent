"""Chrome E2E (Lane-C): a page far longer than the model's share is cut, and the full copy the card offers opens in the drawer.

The model is scripted: it reads the page and cites it, so the node tests what the product does with a long result (where
the stored copy is filed, what the card and the drawer show of it, whether a reloaded chat still offers it) and not what a
model makes of the page. Each node reads the turn from the server's stored message, from the page's store and DOM, and
from what the tool handed the model.

- a long page: cut for the model, its full copy filed on the web_fetch step alone, and opened in the drawer the card offers
- the same after the chat is reloaded: the card is rebuilt from what the server stored
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlencode

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    http_json,
    reload_mcp_page,
    wait_for_state,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.evicted_drawer_selectors import DRAWER_MOUNT_WAIT_JS, VIEW_FULL_OUTPUT_JS, drawer_ready_js
from tests.support.scripted_web_fetch_model import FetchPlan, ScriptedWebFetchModel
from tests.support.web_fetch_chat_e2e import (
    WebFetchChat,
    WebFetchTurn,
    assert_every_marker_resolves,
    panel_text,
    print_turn_evidence,
    read_reply_row,
    read_with_web_fetch,
)

_LONG_PAGE = "https://en.wikipedia.org/wiki/Python_(programming_language)"
_LONG_PROMPT = f"请调用 web_fetch_tool 读取 {_LONG_PAGE} ，告诉我 Python 语言的创造者是谁，并用【编号】标注来源。"
_PLAN = FetchPlan(urls=(_LONG_PAGE,), answer="Python was created by Guido van Rossum.")
# The page's first paragraph names Python's creator: it is within the model's share, however long the page is.
_CREATOR_NAME = re.compile(r"Guido|van Rossum", re.IGNORECASE)
# The model's share of one page is 12,000 characters; the stored copy holds the page far beyond it.
_MODEL_SHARE_CHARS = 36_000
_DRAWER_PAGE_LINES = 1_000

# The size badge and the "view full" button sit in one rounded block of the step card: the compact saved-copy card, which
# a live step and a step rebuilt from the stored message both show (neither carries terminal text).
_EVICTED_FOOTER_JS = """(() => {
  const button = document.querySelector('[data-testid="evicted-view-full-output"]');
  const block = button?.closest('div.rounded-xl');
  return { ready: block instanceof HTMLElement, text: block instanceof HTMLElement ? block.innerText : null };
})()"""


def _open_full_copy(client: ChromeMcpClient, page: McpPage, chat: WebFetchChat) -> dict[str, object]:
    row = read_reply_row(client, page)
    steps = row["steps"]
    assert isinstance(steps, list) and any(step.get("evicted_file_ref") for step in steps), (
        f"no web_fetch step on the page holds a stored copy: steps={json.dumps(steps, ensure_ascii=False)[:800]}\n"
        f"--- backend log since the chat was opened ---\n{chat.backend_log(60)}"
    )
    card = panel_text(client, page)
    footer = wait_for_state(client, page, _EVICTED_FOOTER_JS, timeout_sec=30.0)
    wait_for_state(client, page, VIEW_FULL_OUTPUT_JS, timeout_sec=30.0)
    wait_for_state(client, page, DRAWER_MOUNT_WAIT_JS, timeout_sec=90.0)
    drawer = wait_for_state(client, page, drawer_ready_js(f"URL: {_LONG_PAGE}"), timeout_sec=90.0)
    return {"card": card, "footer": footer["text"], "drawer": drawer["sample"]}


def _evicted_page(chat_id: str, ref: str, *, offset: int, limit: int) -> dict[str, object]:
    query = urlencode({"chat_id": chat_id, "filename": ref, "offset": offset, "limit": limit})
    served = http_json("GET", f"{get_e2e_api_url()}/api/v1/files/evicted?{query}")
    assert isinstance(served, dict), served
    return served


def _read_whole_copy(chat_id: str, ref: str) -> tuple[str, int]:
    """The stored copy as the drawer reads it, page by page, and the line count the server reports."""
    pages: list[str] = []
    offset, total_lines = 0, None
    while total_lines is None or offset < total_lines:
        served = _evicted_page(chat_id, ref, offset=offset, limit=_DRAWER_PAGE_LINES)
        total_lines = int(str(served["total_lines"]))
        pages.append(str(served["content"]))
        offset += _DRAWER_PAGE_LINES
    return "".join(pages), total_lines


def _assert_one_copy_behind_card_drawer_and_message(turn: WebFetchTurn, model: ScriptedWebFetchModel) -> None:
    """The saved message files the stored copy on the web_fetch step alone; the card, the drawer, the server and the model agree on it."""
    assert turn.copy_holders == ["web_fetch_tool"], (
        f"the stored copy is not filed on one web_fetch step: holders={turn.copy_holders} "
        f"steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    )
    step = next(step for step in turn.steps if step.get("evicted_file_ref"))
    ref, total_lines, stored_chars = str(step["evicted_file_ref"]), step["evicted_total_lines"], step["evicted_stored_chars"]
    assert isinstance(total_lines, int) and isinstance(stored_chars, int), step
    # A page is no terminal output: the card of a reloaded chat is the saved-copy card the stream drew, not a terminal.
    assert not step.get("stdout"), f"the web_fetch step carries terminal text: {step.get('stdout')!r}"
    assert "LARGE OUTPUT TRUNCATED" not in str(turn.seen["card"]), f"the step card shows a terminal notice: {turn.seen['card']!r}"
    print(f"E2E_WEB_FETCH_COPY[{turn.chat_id}]: ref={ref} lines={total_lines} chars={stored_chars}", flush=True)
    print(f"E2E_WEB_FETCH_COPY_STEP[{turn.chat_id}]: status={step.get('status')!r} stdout={step.get('stdout')!r}", flush=True)
    print(f"E2E_WEB_FETCH_COPY_FOOTER[{turn.chat_id}]: {turn.seen['footer']!r}", flush=True)
    print(f"E2E_WEB_FETCH_COPY_CARD[{turn.chat_id}]: {str(turn.seen['card'])[:600]!r}", flush=True)

    # The badge the card prints, the copy the drawer opens and the file the model was told about are one file.
    shown_numbers = {int(re.sub(r"\D", "", token)) for token in re.findall(r"\d[\d,.]*", str(turn.seen["footer"]))}
    assert total_lines in shown_numbers, f"the card's badge does not show the copy's {total_lines} lines: {turn.seen['footer']!r}"
    assert ref in model.tool_texts[-1], f"the model was not told about the stored copy {ref}: {model.tool_texts[-1][-600:]!r}"
    copy, served_lines = _read_whole_copy(turn.chat_id, ref)
    assert served_lines == total_lines, (served_lines, total_lines)
    assert len(copy) == stored_chars > _MODEL_SHARE_CHARS, (
        f"the stored copy is not the whole page: {len(copy)} of {stored_chars} characters"
    )


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_long_page_is_cut_and_its_full_copy_opens_in_the_drawer_the_card_offers(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewflong", _LONG_PROMPT, inspect=_open_full_copy)
    print_turn_evidence("LONG", turn)

    _assert_one_copy_behind_card_drawer_and_message(turn, model)
    assert _CREATOR_NAME.search(model.tool_texts[-1]), "the creator named in the page's first paragraph did not reach the model"
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"


def _reload_and_open_full_copy(client: ChromeMcpClient, page: McpPage, chat: WebFetchChat) -> dict[str, object]:
    reload_mcp_page(client, page, target_url=chat.chat_url, timeout_ms=90_000)
    read_reply_row(client, page, page_url=chat.chat_url)
    return _open_full_copy(client, page, chat)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_reloaded_chat_of_a_long_page_still_offers_the_full_copy(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewflongre", _LONG_PROMPT, inspect=_reload_and_open_full_copy)
    print_turn_evidence("LONG_RELOAD", turn)

    # The page was reloaded before the card was read: the card is rebuilt from what the server stored, not from the stream.
    _assert_one_copy_behind_card_drawer_and_message(turn, model)
