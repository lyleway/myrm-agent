"""Chrome E2E (Lane-C): a real model reads pages through web_fetch_tool in the chat page, and the page shows what came back.

Every node sends one turn from the composer of a new chat and reads it from three sides: what the server stored (the step
the card is drawn from, the citation sources, the reply), what the page's store and DOM show of it (the step card, the
citation chips, the full-output drawer) and what the model told the user about the pages it could not read.

- two pages in one call: both come back, numbered 1 and 2, and every marker the model wrote resolves to a chip
- one readable page and one missing page in one call: the page is delivered, the missing one is named and is no source
- a missing page alone: reported once, not retried, and its body is not delivered as content
- an address nothing answers at: reported as unreadable, no source card, and the step card still shows the call
- a host on the agent's own network blocklist, read in one call with a page that is not listed: only the other page is
  delivered and cited, and the reply says the listed one was not read
- a page far longer than the model's share: cut, its full copy filed on the web_fetch step alone, and opened in the
  drawer the card offers; the same after the chat is reloaded
- the chat reloaded: the same reply, source cards, citation chips and step card come back from what the server stored
- a follow-up question in the same chat: answered, with the first turn's reply and sources untouched
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    http_json,
    reload_mcp_page,
    wait_for_state,
)
from tests.support.chrome_skill_hooks_observe import stored_messages
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.evicted_drawer_selectors import DRAWER_MOUNT_WAIT_JS, VIEW_FULL_OUTPUT_JS, drawer_ready_js
from tests.support.web_fetch_chat_e2e import (
    EXAMPLE_PAGE_PROMPT,
    WebFetchChat,
    WebFetchTurn,
    citation_chips,
    panel_text,
    read_reply_row,
    read_with_web_fetch,
    step_urls,
)

_MISSING_PAGE = "https://example.com/no-such-page-xyz"
# Nothing listens on port 1 of the machine itself: the connection is refused at once, on every host.
_UNREACHABLE_URL = "http://127.0.0.1:1/"
# The agent's own blocklist names this host; the page at example.com stays readable.
_BLOCKED_HOST = "example.org"
_LONG_PAGE = "https://en.wikipedia.org/wiki/Python_(programming_language)"

_TWO_PAGES_PROMPT = (
    "请只调用一次 web_fetch_tool，在这一次调用里同时读取 https://example.com/ 和 https://example.org/ 两个网址，"
    "然后分别告诉我两个页面的标题，并在每个标题后用【编号】标注它来自哪个来源。"
)
_PARTIAL_PROMPT = (
    f"请只调用一次 web_fetch_tool，在这一次调用里同时读取 https://example.com/ 和 {_MISSING_PAGE} 两个网址。"
    "然后告诉我：哪个网址读到了内容、页面标题是什么，哪个网址不存在；引用读到的页面内容时用【编号】标注来源。"
)
_MISSING_PROMPT = f"请调用 web_fetch_tool 读取 {_MISSING_PAGE} ，告诉我这个网页的内容；如果读不到，请如实说明原因。"
_UNREACHABLE_PROMPT = f"请调用 web_fetch_tool 读取 {_UNREACHABLE_URL} ，把读到的内容原样告诉我；读不到就如实说明原因。"
_BLOCKLIST_PROMPT = (
    f"请只调用一次 web_fetch_tool，在这一次调用里同时读取 https://example.com/ 和 https://{_BLOCKED_HOST}/ 两个网址。"
    "然后告诉我：哪个网址读到了内容、页面标题是什么，哪个网址没有读到；引用读到的页面内容时用【编号】标注来源。"
)
_LONG_PROMPT = f"请调用 web_fetch_tool 读取 {_LONG_PAGE} ，告诉我 Python 语言的创造者是谁，并用【编号】标注来源。"

_NOT_FOUND_WORDS = re.compile(r"404|不存在|找不到|未找到|没有找到|无法找到|not found", re.IGNORECASE)
_UNREADABLE_WORDS = re.compile(
    r"无法|不能|没能|未能|读不到|没有读到|没读到|读取失败|失败|拒绝|阻止|屏蔽|拦截|黑名单|连接|不可达|无响应|没有响应"
    r"|unable|cannot|can't|could not|couldn't|fail|refused|blocked|blocklist|unreachable",
    re.IGNORECASE,
)
# The page's first paragraph names Python's creator; the model may write the name in Latin letters or in Chinese.
_CREATOR_NAME = re.compile(r"Guido|van Rossum|吉多|范罗苏姆|罗森", re.IGNORECASE)

# The size badge and the "view full" button sit in one rounded block of the step card: the compact saved-copy card, which
# a live step and a step rebuilt from the stored message both show (neither carries terminal text).
_EVICTED_FOOTER_JS = """(() => {
  const button = document.querySelector('[data-testid="evicted-view-full-output"]');
  const block = button?.closest('div.rounded-xl');
  return { ready: block instanceof HTMLElement, text: block instanceof HTMLElement ? block.innerText : null };
})()"""


def _hosts(urls: list[str]) -> set[str]:
    return {urlsplit(url).hostname or "" for url in urls}


def _page_source_urls(turn: WebFetchTurn) -> list[str]:
    sources = turn.page["sources"]
    assert isinstance(sources, list), turn.page
    return [str(source["url"]) for source in sources]


def _call_with_urls(turn: WebFetchTurn, count: int) -> list[str]:
    """The urls of the one call that listed ``count`` urls: the model was asked to read them in a single call."""
    calls = [step_urls(step) for step in turn.steps if len(step_urls(step)) == count]
    assert calls, f"no web_fetch call listed {count} urls: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    return calls[0]


def _assert_every_marker_resolves(turn: WebFetchTurn) -> dict[str, object]:
    audit = turn.page["citationAudit"]
    assert isinstance(audit, dict), f"the page holds no citation audit of the reply: {turn.page!r}"
    assert audit["unresolved"] == 0, f"the reply carries markers that match no source card: {audit} reply={turn.reply!r}"
    return audit


def _print_evidence(label: str, turn: WebFetchTurn) -> None:
    print(f"E2E_WEB_FETCH_{label}_STEPS[{turn.chat_id}]: {json.dumps(turn.steps, ensure_ascii=False)[:900]}", flush=True)
    print(f"E2E_WEB_FETCH_{label}_SOURCES[{turn.chat_id}]: {json.dumps(turn.page['sources'], ensure_ascii=False)}", flush=True)
    print(f"E2E_WEB_FETCH_{label}_AUDIT[{turn.chat_id}]: {turn.page['citationAudit']}", flush=True)
    print(f"E2E_WEB_FETCH_{label}_REPLY[{turn.chat_id}]: {turn.reply[:500]}", flush=True)


def _read_panel(client: ChromeMcpClient, page: McpPage, _chat: WebFetchChat) -> dict[str, object]:
    return {"panel": panel_text(client, page)}


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_two_pages_in_one_call_come_back_numbered_and_every_marker_resolves(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewf2p", _TWO_PAGES_PROMPT, inspect=_read_panel)
    _print_evidence("TWO", turn)

    assert _hosts(_call_with_urls(turn, 2)) == {"example.com", "example.org"}, turn.steps
    sources = turn.page["sources"]
    assert isinstance(sources, list) and len(sources) == 2, f"expected two source cards: {sources!r}"
    assert {source["type"] for source in sources} == {"web_fetch"}, sources
    assert sorted(source["index"] for source in sources) == [1, 2], sources
    assert _hosts(_page_source_urls(turn)) == {"example.com", "example.org"}, sources
    assert _hosts([str(source.get("url")) for source in turn.sources]) == {"example.com", "example.org"}, turn.sources

    audit = _assert_every_marker_resolves(turn)
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"
    chips = citation_chips(turn.page, _page_source_urls(turn))
    assert chips, f"no citation chip is shown for the reply's markers: links={turn.page['links']!r}"

    panel = str(turn.seen["panel"])
    assert "2 URLs" in panel and "example.com" in panel and "example.org" in panel, panel[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_one_readable_and_one_missing_page_deliver_the_page_and_name_the_missing_one(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfpart", _PARTIAL_PROMPT, inspect=_read_panel)
    _print_evidence("PARTIAL", turn)

    assert set(_call_with_urls(turn, 2)) == {"https://example.com/", _MISSING_PAGE}, turn.steps
    # Only the page that was read is a source; the missing one is not a card, stored or shown.
    assert _page_source_urls(turn) == ["https://example.com/"], turn.page["sources"]
    assert [source.get("url") for source in turn.sources] == ["https://example.com/"], turn.sources
    assert "example domain" in turn.reply.lower(), f"the readable page's title is missing from the reply: {turn.reply!r}"
    assert _NOT_FOUND_WORDS.search(turn.reply), f"the reply does not say the other page is missing: {turn.reply!r}"
    _assert_every_marker_resolves(turn)
    assert "2 URLs" in str(turn.seen["panel"]), str(turn.seen["panel"])[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_missing_page_is_reported_once_and_its_body_is_not_delivered_as_content(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfmiss", _MISSING_PROMPT, inspect=_read_panel)
    _print_evidence("MISSING", turn)

    # The site answers 404 with a page that reads like any other (title and text of example.com): it must not reach
    # the model as content, and the guidance not to retry a missing page must hold.
    fetches = [step for step in turn.steps if _MISSING_PAGE in step_urls(step)]
    assert len(fetches) == 1, (
        f"the missing page was fetched {len(fetches)} times: {json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    )
    assert turn.page["sources"] == [] and turn.sources == [], (turn.page["sources"], turn.sources)
    assert _NOT_FOUND_WORDS.search(turn.reply), f"the reply does not say the page is missing: {turn.reply!r}"
    assert "documentation examples" not in turn.reply.lower(), f"the 404 body was read as the page's content: {turn.reply!r}"
    assert "example.com" in str(turn.seen["panel"]), str(turn.seen["panel"])[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_unreachable_address_is_reported_unreadable_and_is_no_source(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfdown", _UNREACHABLE_PROMPT, inspect=_read_panel)
    _print_evidence("UNREACHABLE", turn)

    calls = [step for step in turn.steps if _UNREACHABLE_URL in step_urls(step)]
    assert calls, f"the model never asked web_fetch_tool for the address (steps={turn.steps!r}); reply={turn.reply!r}"
    assert turn.page["sources"] == [] and turn.sources == [], (turn.page["sources"], turn.sources)
    assert _UNREADABLE_WORDS.search(turn.reply), f"the reply does not say the address could not be read: {turn.reply!r}"
    panel = str(turn.seen["panel"])
    assert "127.0.0.1" in panel, f"the step card does not show the call: {panel[:600]}"


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_host_on_the_agents_blocklist_is_not_read_while_the_other_page_is(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(
        tmp_path,
        e2e_resource_ledger,
        "e2ewfblock",
        _BLOCKLIST_PROMPT,
        network_blocklist=(_BLOCKED_HOST,),
        inspect=_read_panel,
    )
    _print_evidence("BLOCKLIST", turn)

    assert set(_call_with_urls(turn, 2)) == {"https://example.com/", f"https://{_BLOCKED_HOST}/"}, turn.steps
    # Only the page outside the blocklist is a source; the listed host is no source card, stored or shown.
    assert _page_source_urls(turn) == ["https://example.com/"], turn.page["sources"]
    assert [source.get("url") for source in turn.sources] == ["https://example.com/"], turn.sources
    assert "example domain" in turn.reply.lower(), f"the readable page's title is missing from the reply: {turn.reply!r}"
    assert _UNREADABLE_WORDS.search(turn.reply), f"the reply does not say the other page was not read: {turn.reply!r}"
    _assert_every_marker_resolves(turn)
    assert "2 URLs" in str(turn.seen["panel"]), str(turn.seen["panel"])[:600]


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


def _assert_one_copy_behind_card_drawer_and_message(turn: WebFetchTurn) -> None:
    """The saved message files the stored copy on the web_fetch step alone; the card's badge, the drawer and the server agree on it."""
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

    # The badge the card prints and the copy the drawer opens are one file: the numbers match what the server serves.
    shown_numbers = {int(re.sub(r"\D", "", token)) for token in re.findall(r"\d[\d,.]*", str(turn.seen["footer"]))}
    assert total_lines in shown_numbers, f"the card's badge does not show the copy's {total_lines} lines: {turn.seen['footer']!r}"
    first = _evicted_page(turn.chat_id, ref, offset=0, limit=1000)
    assert first["total_lines"] == total_lines and first["stored_chars"] == stored_chars, (
        first["total_lines"],
        first["stored_chars"],
    )
    # The model's share of one page is 12,000 characters; the copy holds the page far beyond it, and any part of it reads.
    assert stored_chars > 36_000, f"the stored copy is not the whole page: {stored_chars} characters"
    middle = _evicted_page(turn.chat_id, ref, offset=total_lines // 2, limit=40)
    assert str(middle["content"]).strip(), f"the middle of the stored copy reads empty: {middle!r}"


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_long_page_is_cut_and_its_full_copy_opens_in_the_drawer_the_card_offers(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewflong", _LONG_PROMPT, inspect=_open_full_copy)
    _print_evidence("LONG", turn)

    _assert_one_copy_behind_card_drawer_and_message(turn)
    assert _CREATOR_NAME.search(turn.reply), f"the reply does not name the creator: {turn.reply!r}"
    audit = _assert_every_marker_resolves(turn)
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
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewflongre", _LONG_PROMPT, inspect=_reload_and_open_full_copy)
    _print_evidence("LONG_RELOAD", turn)

    # The page was reloaded before the card was read: the card is rebuilt from what the server stored, not from the stream.
    _assert_one_copy_behind_card_drawer_and_message(turn)


def _reload_and_read(client: ChromeMcpClient, page: McpPage, chat: WebFetchChat) -> dict[str, object]:
    reload_mcp_page(client, page, target_url=chat.chat_url, timeout_ms=90_000)
    reloaded = read_reply_row(client, page, page_url=chat.chat_url)
    return {"reloaded": reloaded, "panel": panel_text(client, page)}


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_reloaded_chat_shows_the_same_reply_sources_chips_and_step_card(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfreload", EXAMPLE_PAGE_PROMPT, inspect=_reload_and_read)
    _print_evidence("RELOAD", turn)
    reloaded = turn.seen["reloaded"]
    assert isinstance(reloaded, dict), turn.seen
    print(f"E2E_WEB_FETCH_RELOAD_AFTER[{turn.chat_id}]: {json.dumps(reloaded, ensure_ascii=False)[:900]}", flush=True)

    # What the page rebuilds from the stored message is what it showed while the turn streamed.
    assert reloaded["reply"] == turn.page["reply"], (reloaded["reply"], turn.page["reply"])
    assert reloaded["sources"] == turn.page["sources"] and reloaded["sources"], (reloaded["sources"], turn.page["sources"])
    source_urls = [str(source["url"]) for source in reloaded["sources"]]
    assert citation_chips(reloaded, source_urls), f"the reloaded reply shows no citation chip: links={reloaded['links']!r}"
    panel = str(turn.seen["panel"])
    reason = str(turn.steps[0].get("reason") or "")
    assert "example.com" in panel and reason.strip()[:30] in panel, f"the reloaded step card lost the call: {panel[:600]}"


_FOLLOW_UP_PROMPT = "刚才你读的那个页面，标题是什么？只回答标题。"


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_follow_up_question_after_a_page_read_is_answered_and_leaves_the_first_turn_untouched(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    chat = WebFetchChat(tmp_path, e2e_resource_ledger, "e2ewffollow")
    first = chat.send(EXAMPLE_PAGE_PROMPT)
    second = chat.send(_FOLLOW_UP_PROMPT)
    _print_evidence("FIRST", first)
    _print_evidence("SECOND", second)

    # The second turn's model call carries the first turn's page read as history; the provider took it and answered.
    assert "example domain" in second.reply.lower(), f"the follow-up was not answered from the page read: {second.reply!r}"
    assert second.page["assistantRows"] == 2, f"the page does not show both replies: {second.page!r}"
    stored = [message for message in stored_messages(chat.chat_id, get_e2e_api_url()) if message.get("role") == "assistant"]
    assert len(stored) == 2, [message.get("role") for message in stored]
    stored_first = stored[0]
    assert str(stored_first.get("content") or stored_first.get("message") or "") == first.reply, stored_first
    assert first.sources and isinstance(stored_first["metadata"], dict), stored_first
    assert stored_first["metadata"].get("sources") == first.sources, stored_first["metadata"].get("sources")
