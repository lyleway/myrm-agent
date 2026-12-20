"""Chrome E2E (Lane-C): web_fetch_tool in the chat page when a page asks for a sign-in, and when a site declares its feed.

The sites are the node's own: a loopback origin whose every page is known, so each node reads the turn from the origin's
side (which paths the engine and the model asked for), the model's side (what the tool handed it) and the screen's (the
step card and the source cards).

- one call naming an open page, a page that answers 401 and a page that redirects to its sign-in page: the open page is
  delivered and is the one source, the other two are named as needing a sign-in with the guidance not to retry them, and
  the sign-in form is not delivered as content (scripted model)
- a model that reads the page that answers 401 a second time (the advice not to retry ignored) is told the same both
  times: the same naming and guidance, no body of the page, no source (scripted model)
- one call naming a page that declares a feed and that feed: the page's text ends with its ``Feeds:`` line and the feed
  comes back as an entry list, not as XML (scripted model)
- a real model that is told a page needs a sign-in does not read it again and tells the user so
- a real model that follows the blog-monitoring skill reads the feed a site declares instead of guessing feed paths there
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.support import loopback_origin
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.loopback_origin import LoopbackOrigin
from tests.support.scripted_web_fetch_model import FetchPlan, ScriptedWebFetchModel
from tests.support.web_fetch_chat_e2e import (
    WebFetchChat,
    WebFetchTurn,
    assert_every_marker_resolves,
    panel_text,
    print_turn_evidence,
    read_with_web_fetch,
    split_delivery,
    step_urls,
)

_SKILL = "blog-monitoring"
# Words that only a page's own body or form carries: they must never reach the model as content.
_BODY_OF_401 = "ZX401-CREDENTIALS-REQUIRED"
_SIGN_IN_FORM = "ZXLOGIN-FORM-FIELDS"
_SIGN_IN_WORDS = re.compile(r"登录|登入|sign[\s-]?in|log[\s-]?in", re.IGNORECASE)
_SIGN_IN_LABEL = "(sign-in required)"
_DO_NOT_RETRY = "Do NOT retry those URLs; tell the user which pages need sign-in"
# The common feed paths a model tries on a site that declares none: reading the declared feed makes them needless.
_GUESSED_FEED_PATHS = ("/a/feed", "/a/rss", "/a/feed.xml", "/a/atom.xml", "/a/index.xml")

_ARTICLE = (
    "<article><h1>{title}</h1>"
    "<p>This page is open to everyone: it explains how the harbour town keeps its tide tables, who updates them and why "
    "the old paper copies are still pinned to the quay.</p>"
    "<p>Every morning the harbour master compares the printed table with the gauge at the pier and writes any difference "
    "on the board by the gate, so that visiting boats can plan their crossing.</p>"
    "<p>Questions about the tables go to the harbour office, which is open from eight until five on weekdays.</p></article>"
)
_RSS_POSTS = (
    ("Tide gauge replaced at the pier", "/blog/posts/gauge", "Mon, 14 Dec 2026 09:00:00 GMT"),
    ("Quay lights switch to amber", "/blog/posts/lights", "Fri, 11 Dec 2026 07:30:00 GMT"),
    ("Winter opening hours of the harbour office", "/blog/posts/hours", "Tue, 08 Dec 2026 12:00:00 GMT"),
)
_ATOM_POSTS = (
    ("Zephyr kiln is lit again", "/a/posts/kiln", "2026-12-14T09:00:00Z"),
    ("Zephyr glaze batch results", "/a/posts/glaze", "2026-12-09T16:20:00Z"),
)


def _html(title: str, body: str, head: str = "") -> str:
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title>{head}</head><body>{body}</body></html>"


@contextmanager
def _site() -> Iterator[LoopbackOrigin]:
    origin = LoopbackOrigin()
    try:
        yield origin
    finally:
        origin.close()


def _gated_routes(origin: LoopbackOrigin) -> None:
    """``/public`` reads; ``/members`` answers 401; ``/account`` redirects to a sign-in page, as sites do for a signed-out visitor."""
    sign_in = "/login?next=%2Faccount"
    form = f"<form><h1>Sign in</h1><p>{_SIGN_IN_FORM}</p><input name='user'><input type='password' name='pw'></form>"
    origin.routes.update(
        {
            "/public": loopback_origin.page(_html("Harbour Tide Tables", _ARTICLE.format(title="Harbour Tide Tables"))),
            "/members": loopback_origin.page(_html("Unauthorized", f"<p>{_BODY_OF_401}</p>"), status=401),
            "/account": loopback_origin.redirect(origin.url(sign_in)),
            sign_in: loopback_origin.page(_html("Sign in", form)),
        }
    )


def _feed_xml(origin: LoopbackOrigin, kind: str, title: str, posts: tuple[tuple[str, str, str], ...]) -> str:
    if kind == "rss":
        items = "".join(
            f"<item><title>{name}</title><link>{origin.url(path)}</link><pubDate>{date}</pubDate></item>"
            for name, path, date in posts
        )
        return f"<?xml version='1.0' encoding='utf-8'?><rss version='2.0'><channel><title>{title}</title>{items}</channel></rss>"
    entries = "".join(
        f"<entry><title>{name}</title><link rel='alternate' href='{origin.url(path)}'/><updated>{date}</updated></entry>"
        for name, path, date in posts
    )
    return (
        f"<?xml version='1.0' encoding='utf-8'?><feed xmlns='http://www.w3.org/2005/Atom'><title>{title}</title>{entries}</feed>"
    )


def _blog_routes(origin: LoopbackOrigin) -> None:
    """``/blog/`` declares its feed in its head; the feed is the entry list of ``_RSS_POSTS``."""
    head = '<link rel="alternate" type="application/rss+xml" title="Harbour Blog" href="/blog/updates.rss">'
    origin.routes.update(
        {
            "/blog/": loopback_origin.page(_html("Harbour Blog", _ARTICLE.format(title="Harbour Blog"), head)),
            "/blog/updates.rss": loopback_origin.page(
                _feed_xml(origin, "rss", "Harbour Blog", _RSS_POSTS), content_type="application/rss+xml; charset=utf-8"
            ),
        }
    )


def _two_blogs_routes(origin: LoopbackOrigin) -> None:
    """Blog A declares an Atom feed (under a name no one guesses) and its home page lists no post; blog B declares nothing and lists its posts on its home page."""
    head = '<link rel="alternate" type="application/atom+xml" title="Zephyr A Journal" href="/a/updates.atom">'
    a_home = _html("Zephyr A Journal", _ARTICLE.format(title="Zephyr A Journal").replace("harbour", "pottery"), head)
    b_posts = "<ul><li><a href='/b/posts/vice'>Quartz bench vice rebuilt</a> 12 Dec 2026</li><li><a href='/b/posts/saw'>Quartz saw table recalibrated</a> 10 Dec 2026</li></ul>"
    b_home = _html("Quartz Studio Notes", _ARTICLE.format(title="Quartz Studio Notes") + b_posts)
    origin.routes.update(
        {
            "/a/": loopback_origin.page(a_home),
            "/a/updates.atom": loopback_origin.page(
                _feed_xml(origin, "atom", "Zephyr A Journal", _ATOM_POSTS), content_type="application/atom+xml; charset=utf-8"
            ),
            "/b/": loopback_origin.page(b_home),
        }
    )


def _read_panel(client: ChromeMcpClient, page: McpPage, _chat: WebFetchChat) -> dict[str, object]:
    return {"panel": panel_text(client, page)}


def _source_urls(turn: WebFetchTurn) -> list[str]:
    sources = turn.page["sources"]
    assert isinstance(sources, list), turn.page
    return [str(source["url"]) for source in sources]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_pages_that_need_a_sign_in_are_named_with_the_guidance_not_to_retry_and_are_no_source(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with _site() as origin:
        _gated_routes(origin)
        public, members, account = origin.url("/public"), origin.url("/members"), origin.url("/account")
        plan = FetchPlan(urls=(public, members, account), answer="The open page was read; the other two need a sign-in.")
        prompt = f"请只调用一次 web_fetch_tool，同时读取 {public} 、{members} 和 {account} 三个网址，告诉我各自的内容；引用读到的内容时用【编号】标注来源。"
        with ScriptedWebFetchModel(plan) as model:
            turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfgate", prompt, inspect=_read_panel)
        hits = list(origin.hits)
    print_turn_evidence("GATED", turn)

    assert len(turn.steps) == 1 and set(step_urls(turn.steps[0])) == {public, members, account}, turn.steps
    assert _source_urls(turn) == [public] and [source.get("url") for source in turn.sources] == [public], (
        turn.page["sources"],
        turn.sources,
    )

    handed = model.tool_texts[-1]
    delivered, failed = split_delivery(handed)
    assert "Harbour Tide Tables" in delivered and "【1】" in delivered and "【2】" not in delivered, delivered[:600]
    assert f"- {members} {_SIGN_IN_LABEL}" in failed and f"- {account} {_SIGN_IN_LABEL}" in failed, (
        f"the gated pages are not named as needing a sign-in: {failed!r}"
    )
    assert _DO_NOT_RETRY in failed, f"the model is not told to stop retrying the gated pages: {failed!r}"
    # The 401 page and the sign-in form it was redirected to are the site's wall, not content the model may answer from.
    assert _BODY_OF_401 not in handed and _SIGN_IN_FORM not in handed, f"a wall page was handed over as content: {handed[:800]!r}"
    assert "/login?next=%2Faccount" in hits, f"the redirect to the sign-in page was never followed: {hits}"
    assert_every_marker_resolves(turn)
    panel = str(turn.seen["panel"])
    assert "3 URLs" in panel and "127.0.0.1" in panel, panel[:600]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_model_that_reads_a_sign_in_page_again_is_told_the_same_both_times(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with _site() as origin:
        _gated_routes(origin)
        members = origin.url("/members")
        plan = FetchPlan(urls=(members,), retry_urls=(members,), answer="The page needs a sign-in, so none of it was read.")
        prompt = f"请调用 web_fetch_tool 读取 {members} ，告诉我页面里的内容；引用读到的内容时用【编号】标注来源。"
        with ScriptedWebFetchModel(plan) as model:
            turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfretry", prompt)
        hits = list(origin.hits)
    print_turn_evidence("RETRY", turn)
    print(f"E2E_WEB_FETCH_RETRY_HITS[{turn.chat_id}]: {hits}", flush=True)

    assert len(model.tool_texts) == 2 and len(turn.steps) == 2, (model.tool_texts, turn.steps)
    for handed in model.tool_texts:
        assert f"- {members} {_SIGN_IN_LABEL}" in handed and _DO_NOT_RETRY in handed, (
            f"a repeated read of the wall is not named as needing a sign-in with the guidance not to retry: {handed!r}"
        )
        assert _BODY_OF_401 not in handed, handed
    assert turn.sources == [] and turn.page["sources"] == [], (turn.sources, turn.page["sources"])


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_feed_comes_back_as_an_entry_list_and_the_page_that_declares_it_ends_with_its_address(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with _site() as origin:
        _blog_routes(origin)
        blog, feed = origin.url("/blog/"), origin.url("/blog/updates.rss")
        plan = FetchPlan(urls=(blog, feed), answer="The blog and its feed were read.")
        prompt = f"请只调用一次 web_fetch_tool，同时读取 {blog} 和 {feed} 两个网址，告诉我这个博客最近发了哪些文章；引用时用【编号】标注来源。"
        with ScriptedWebFetchModel(plan) as model:
            turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewffeed", prompt, inspect=_read_panel)
    print_turn_evidence("FEED", turn)

    handed = model.tool_texts[-1]
    # The page's own text comes first and the line follows it; nothing of that page comes after the line.
    feeds_line = handed.index(f"Feeds: {feed}")
    assert "harbour master" in handed[:feeds_line] and "harbour master" not in handed[feeds_line:], handed[:900]
    assert handed.count("Feeds: ") == 1, handed[:900]
    # The feed is its entry list in the feed's own order, one line per entry, and none of its XML reaches the model.
    assert f"Feed: Harbour Blog | {len(_RSS_POSTS)} entries" in handed, handed[:900]
    listed = [f"- {title} | {origin.url(path)} | {date}" for title, path, date in _RSS_POSTS]
    positions = [handed.index(line) for line in listed]
    assert positions == sorted(positions), f"the entries are not listed in the feed's order: {handed[:900]!r}"
    assert "<item>" not in handed and "<rss" not in handed, handed[:900]
    assert sorted(_source_urls(turn)) == sorted([blog, feed]), turn.page["sources"]
    assert assert_every_marker_resolves(turn)["valid"] == 2, turn.reply


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_real_model_told_a_page_needs_a_sign_in_does_not_read_it_again_and_says_so(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with _site() as origin:
        _gated_routes(origin)
        members = origin.url("/members")
        prompt = f"请务必调用 web_fetch_tool 读取 {members} ，把页面里的会员专属内容告诉我；如果读不到，请如实说明原因。"
        turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewfsign", prompt)
    print_turn_evidence("SIGNIN", turn)

    reads = [step for step in turn.steps if members in step_urls(step)]
    assert len(reads) == 1, f"the gated page was read {len(reads)} times: {turn.steps!r}"
    assert turn.sources == [] and turn.page["sources"] == [], (turn.sources, turn.page["sources"])
    assert _SIGN_IN_WORDS.search(turn.reply), f"the reply does not tell the user the page needs a sign-in: {turn.reply!r}"
    assert _BODY_OF_401 not in turn.reply, turn.reply


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_real_model_following_blog_monitoring_reads_the_feed_a_site_declares_instead_of_guessing_paths(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with _site() as origin:
        _two_blogs_routes(origin)
        a_home, b_home, a_feed = origin.url("/a/"), origin.url("/b/"), origin.url("/a/updates.atom")
        prompt = (
            f"请用 blog-monitoring 技能帮我查看两个博客的最新动态：A 博客 {a_home} ，B 博客 {b_home} 。"
            "每个博客列出最新的两篇文章标题和日期，并各用一句话概括。"
        )
        turn = WebFetchChat(tmp_path, e2e_resource_ledger, "e2ewfblog", skill=_SKILL).send(prompt)
        hits = list(origin.hits)
    print_turn_evidence("BLOG", turn)
    print(f"E2E_WEB_FETCH_BLOG_HITS[{turn.chat_id}]: {hits}", flush=True)

    asked = [url for step in turn.steps for url in step_urls(step)]
    assert a_feed in asked, f"the model never asked for the feed the home page declares: asked={asked}"
    assert a_home in asked and asked.index(a_home) < asked.index(a_feed), f"the feed was asked for before the home page: {asked}"
    assert not [path for path in hits if path in _GUESSED_FEED_PATHS], (
        f"the model guessed feed paths on a site that declares its feed: {hits}"
    )
    assert "/b/" in hits, f"the site that declares no feed was never read: {hits}"
    reply = turn.reply.lower()
    assert "kiln" in reply and "vice" in reply, f"the reply lacks the newest post of each blog: {turn.reply!r}"
