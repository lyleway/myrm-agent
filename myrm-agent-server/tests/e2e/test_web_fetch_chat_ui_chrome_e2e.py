"""Chrome E2E (Lane-C): pages read through web_fetch_tool in the chat page, and the page shows what came back.

Every node sends one turn from the composer of a new chat and reads it from three sides: what the server stored (the step
the card is drawn from, the citation sources, the reply), what the page's store and DOM show of it (the step card, the
citation chips) and what the tool handed the model (the pages it delivered, the urls it named as unread, and its guidance).
The pages are real ones; the model is scripted, so the nodes test the product's handling of each result and not a model's
wording (``test_web_fetch_live_turn_chrome_e2e`` runs a real model through the tool once).

- two pages in one call: both come back, numbered 1 and 2, and every marker the reply carries resolves to a chip
- one readable page and one missing page in one call: the page is delivered, the missing one is named and is no source
- a missing page alone: named as not found with the guidance not to retry, its body is not delivered, one call only
- an address nothing answers at: named as unread, no source card, and the step card still shows the call
- a call that names a host on the agent's own network blocklist: the policy denies the whole call (nothing is fetched,
  no source card), the step card shows the denial, and the retry that leaves the host out reads the other page as page 1
- the chat reloaded: the same reply, source cards, citation chips and step card come back from what the server stored
- a follow-up question in the same chat: the first turn's page read is carried as history, and the first turn is untouched
The long page and its full copy are in ``test_web_fetch_long_page_chrome_e2e``.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, reload_mcp_page
from tests.support.chrome_skill_hooks_observe import stored_messages
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_web_fetch_model import FetchPlan, ScriptedWebFetchModel
from tests.support.web_fetch_chat_e2e import (
    EXAMPLE_PAGE_PROMPT,
    WebFetchChat,
    WebFetchTurn,
    assert_every_marker_resolves,
    citation_chips,
    panel_text,
    print_turn_evidence,
    read_reply_row,
    read_with_web_fetch,
    split_delivery,
    step_urls,
)

_EXAMPLE_COM = "https://example.com/"
_EXAMPLE_ORG = "https://example.org/"
_MISSING_PAGE = "https://example.com/no-such-page-xyz"
# Nothing listens on port 1 of the machine itself: the connection is refused at once, on every host.
_UNREACHABLE_URL = "http://127.0.0.1:1/"
# The agent's own blocklist names this host; the page at example.com stays readable.
_BLOCKED_HOST = "example.org"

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
    f"请用 web_fetch_tool 读取 https://example.com/ 和 https://{_BLOCKED_HOST}/ 两个网址，告诉我读到了哪个网址、页面标题是什么；"
    "引用读到的页面内容时用【编号】标注来源。"
)
_FOLLOW_UP_PROMPT = "刚才你读的那个页面，标题是什么？只回答标题。"

# The tool's own words for a page that does not exist, and for what the model must then not do.
_NOT_FOUND_LABEL = "HTTP 404/410"
_DO_NOT_RETRY = "Do NOT retry those URLs"


def _hosts(urls: list[str]) -> set[str]:
    return {urlsplit(url).hostname or "" for url in urls}


def _page_source_urls(turn: WebFetchTurn) -> list[str]:
    sources = turn.page["sources"]
    assert isinstance(sources, list), turn.page
    return [str(source["url"]) for source in sources]


def _call_with_urls(turn: WebFetchTurn, count: int) -> list[str]:
    """The urls of the one call that listed ``count`` urls: the model reads them in a single call."""
    calls = [step_urls(step) for step in turn.steps if len(step_urls(step)) == count]
    assert calls, f"no web_fetch call listed {count} urls: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    return calls[0]


def _read_panel(client: ChromeMcpClient, page: McpPage, _chat: WebFetchChat) -> dict[str, object]:
    return {"panel": panel_text(client, page)}


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_two_pages_in_one_call_come_back_numbered_and_every_marker_resolves(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(urls=(_EXAMPLE_COM, _EXAMPLE_ORG), answer="Both pages are titled Example Domain.")
    with ScriptedWebFetchModel(plan) as model:
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewf2p", _TWO_PAGES_PROMPT, inspect=_read_panel)
    print_turn_evidence("TWO", turn)

    assert _hosts(_call_with_urls(turn, 2)) == {"example.com", "example.org"}, turn.steps
    sources = turn.page["sources"]
    assert isinstance(sources, list) and len(sources) == 2, f"expected two source cards: {sources!r}"
    assert sorted(source["index"] for source in sources) == [1, 2], sources
    assert _hosts(_page_source_urls(turn)) == {"example.com", "example.org"}, sources
    assert _hosts([str(source.get("url")) for source in turn.sources]) == {"example.com", "example.org"}, turn.sources

    delivered, failed = split_delivery(model.tool_texts[-1])
    assert "【1】" in delivered and "【2】" in delivered and not failed, (
        f"the model was not handed two numbered pages: {model.tool_texts[-1][:600]!r}"
    )
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] == 2, f"the reply's two markers do not both resolve: {audit} reply={turn.reply!r}"
    chips = citation_chips(turn.page, _page_source_urls(turn))
    assert chips, f"no citation chip is shown for the reply's markers: links={turn.page['links']!r}"
    assert {str(chip["text"]) for chip in chips} == {"1", "2"} and _hosts([str(chip["href"]) for chip in chips]) == {
        "example.com",
        "example.org",
    }, f"the markers are not the numbered chips of the two pages: {chips!r}"

    panel = str(turn.seen["panel"])
    assert "2 URLs" in panel and "example.com" in panel and "example.org" in panel, panel[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_one_readable_and_one_missing_page_deliver_the_page_and_name_the_missing_one(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(urls=(_EXAMPLE_COM, _MISSING_PAGE), answer="Example Domain was read; the other page does not exist (404).")
    with ScriptedWebFetchModel(plan) as model:
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfpart", _PARTIAL_PROMPT, inspect=_read_panel)
    print_turn_evidence("PARTIAL", turn)

    assert set(_call_with_urls(turn, 2)) == {_EXAMPLE_COM, _MISSING_PAGE}, turn.steps
    # Only the page that was read is a source; the missing one is not a card, stored or shown.
    assert _page_source_urls(turn) == [_EXAMPLE_COM], turn.page["sources"]
    assert [source.get("url") for source in turn.sources] == [_EXAMPLE_COM], turn.sources

    delivered, failed = split_delivery(model.tool_texts[-1])
    assert "example domain" in delivered.lower() and "【1】" in delivered and "【2】" not in delivered, delivered[:600]
    assert _MISSING_PAGE in failed and _NOT_FOUND_LABEL in failed, f"the missing page is not named as not found: {failed!r}"
    assert _DO_NOT_RETRY in failed, f"the model is not told to stop retrying the missing page: {failed!r}"
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] == 1, f"the reply's one marker does not resolve to the page that was read: {audit} reply={turn.reply!r}"
    assert "2 URLs" in str(turn.seen["panel"]), str(turn.seen["panel"])[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_missing_page_is_reported_once_and_its_body_is_not_delivered_as_content(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(urls=(_MISSING_PAGE,), answer="That page does not exist (404).")
    with ScriptedWebFetchModel(plan) as model:
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfmiss", _MISSING_PROMPT, inspect=_read_panel)
    print_turn_evidence("MISSING", turn)

    # The site answers 404 with a page that reads like any other (title and text of example.com): it must not reach
    # the model as content, and the guidance not to retry a missing page must hold.
    fetches = [step for step in turn.steps if _MISSING_PAGE in step_urls(step)]
    assert len(fetches) == 1, (
        f"the missing page was fetched {len(fetches)} times: {json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    )
    assert turn.page["sources"] == [] and turn.sources == [], (turn.page["sources"], turn.sources)
    handed = model.tool_texts[-1]
    assert _MISSING_PAGE in handed and _NOT_FOUND_LABEL in handed and _DO_NOT_RETRY in handed, handed[:800]
    assert "documentation examples" not in handed.lower(), f"the 404 body was handed to the model as content: {handed[:800]!r}"
    assert "example.com" in str(turn.seen["panel"]), str(turn.seen["panel"])[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_unreachable_address_is_reported_unreadable_and_is_no_source(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(urls=(_UNREACHABLE_URL,), answer="That address could not be read.")
    with ScriptedWebFetchModel(plan) as model:
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfdown", _UNREACHABLE_PROMPT, inspect=_read_panel)
    print_turn_evidence("UNREACHABLE", turn)

    calls = [step for step in turn.steps if _UNREACHABLE_URL in step_urls(step)]
    assert calls, f"web_fetch_tool was never asked for the address (steps={turn.steps!r})"
    assert turn.page["sources"] == [] and turn.sources == [], (turn.page["sources"], turn.sources)
    _, failed = split_delivery(model.tool_texts[-1])
    assert _UNREACHABLE_URL in failed, f"the model was not told which address could not be read: {model.tool_texts[-1][:600]!r}"
    panel = str(turn.seen["panel"])
    assert "127.0.0.1" in panel, f"the step card does not show the call: {panel[:600]}"


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_call_naming_a_blocklisted_host_is_denied_whole_and_the_retry_without_it_reads_the_other_page(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(
        urls=(_EXAMPLE_COM, _EXAMPLE_ORG),
        answer="Example Domain was read once the blocked host was left out.",
        retry_urls=(_EXAMPLE_COM,),
    )
    with ScriptedWebFetchModel(plan) as model:
        turn = read_with_web_fetch(
            tmp_path,
            e2e_resource_ledger,
            "e2ewfblock",
            _BLOCKLIST_PROMPT,
            network_blocklist=(_BLOCKED_HOST,),
            inspect=_read_panel,
        )
    print_turn_evidence("BLOCKLIST", turn)

    # The first call names the listed host, so the policy denies the whole call: the other page it named is not fetched either.
    assert len(turn.steps) == 2, f"expected the denied call and its retry: {turn.steps}"
    denied, read = turn.steps
    assert set(step_urls(denied)) == {_EXAMPLE_COM, _EXAMPLE_ORG}, denied
    assert denied.get("status") == "error" and denied.get("error_category") == "policy_denied", denied
    assert _BLOCKED_HOST in str(denied.get("error")), denied
    assert step_urls(read) == [_EXAMPLE_COM] and not read.get("error"), read

    # Only the page the retry read is a source, numbered 1: the denied call left no card, stored or shown.
    assert _page_source_urls(turn) == [_EXAMPLE_COM], turn.page["sources"]
    assert [source["index"] for source in turn.page["sources"]] == [1], turn.page["sources"]
    assert [source.get("url") for source in turn.sources] == [_EXAMPLE_COM], turn.sources

    # The model was told which host is blocked and got no page with it; the retry handed it the other page as page 1.
    assert len(model.tool_texts) == 2, model.tool_texts
    denial, delivery = model.tool_texts
    assert _BLOCKED_HOST in denial and "【" not in denial, f"the model was not told which host is blocked: {denial[:600]!r}"
    delivered, failed = split_delivery(delivery)
    assert "【1】" in delivered and "example domain" in delivered.lower() and not failed, delivery[:600]
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] == 1, f"the reply's one marker does not resolve to the page that was read: {audit} reply={turn.reply!r}"

    panel = str(turn.seen["panel"])
    assert _BLOCKED_HOST in panel and "example.com" in panel, (
        f"the step card shows neither the denied call nor the read: {panel[:600]}"
    )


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
    plan = FetchPlan(urls=(_EXAMPLE_COM,), answer="The page is titled Example Domain.")
    with ScriptedWebFetchModel(plan):
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfreload", EXAMPLE_PAGE_PROMPT, inspect=_reload_and_read)
    print_turn_evidence("RELOAD", turn)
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


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_follow_up_question_after_a_page_read_is_answered_and_leaves_the_first_turn_untouched(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(
        urls=(_EXAMPLE_COM,), answer="The page is titled Example Domain.", follow_up=("标题是什么", "Example Domain")
    )
    with ScriptedWebFetchModel(plan) as model:
        chat = WebFetchChat(tmp_path, e2e_resource_ledger, "e2ewffollow")
        first = chat.send(EXAMPLE_PAGE_PROMPT)
        second = chat.send(_FOLLOW_UP_PROMPT)
    print_turn_evidence("FIRST", first)
    print_turn_evidence("SECOND", second)

    # The second turn's model call carries the first turn's page read as history, and its answer is shown and stored.
    carried = model.tool_texts_before("标题是什么")
    assert carried and "example domain" in carried[0].lower(), f"the follow-up's model call carried no page read: {carried!r}"
    assert second.reply == "Example Domain", f"the follow-up's answer is not the one the model gave: {second.reply!r}"
    assert second.page["assistantRows"] == 2, f"the page does not show both replies: {second.page!r}"
    stored = [message for message in stored_messages(chat.chat_id, get_e2e_api_url()) if message.get("role") == "assistant"]
    assert len(stored) == 2, [message.get("role") for message in stored]
    stored_first = stored[0]
    assert str(stored_first.get("content") or stored_first.get("message") or "") == first.reply, stored_first
    assert first.sources and isinstance(stored_first["metadata"], dict), stored_first
    assert stored_first["metadata"].get("sources") == first.sources, stored_first["metadata"].get("sources")
