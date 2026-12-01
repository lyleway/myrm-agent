"""Tests for the pruned-page sufficiency gate."""

from __future__ import annotations

import random
import re
import time
import unicodedata
from collections.abc import Callable

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import FetcherType, FetchResult
from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import ContentPipeline
from myrm_agent_harness.toolkits.web_fetch.processing.static_page_gate import (
    count_visible_markdown_chars,
    pruned_away_the_page,
)


def _gate(*, raw: str, fit: str = "", status_code: int = 200) -> bool:
    return pruned_away_the_page(status_code=status_code, fit_markdown=fit, raw_markdown=raw)


class TestPrunedAwayThePage:
    """Each condition of the gate, at its boundary."""

    def test_fires_when_pruning_emptied_a_page_that_shows_text(self) -> None:
        assert _gate(raw="a" * 1_500) is True

    def test_fires_when_pruning_kept_only_a_sliver(self) -> None:
        assert _gate(fit="a" * 299, raw="a" * 3_000) is True

    def test_does_not_fire_when_pruning_kept_a_tenth_of_the_page(self) -> None:
        assert _gate(fit="a" * 300, raw="a" * 3_000) is False

    def test_does_not_fire_once_pruning_kept_enough_to_read(self) -> None:
        # Both are far below a tenth of the page; only the amount kept differs.
        assert _gate(fit="a" * 1_499, raw="a" * 30_000) is True
        assert _gate(fit="a" * 1_500, raw="a" * 30_000) is False

    def test_does_not_fire_for_a_page_that_shows_too_little(self) -> None:
        assert _gate(raw="a" * 1_499) is False

    @pytest.mark.parametrize("status_code", [199, 301, 403, 404, 500, 503])
    def test_does_not_fire_on_a_non_2xx_status(self, status_code: int) -> None:
        assert _gate(raw="a" * 4_000, status_code=status_code) is False

    def test_does_not_fire_on_empty_markdown(self) -> None:
        assert _gate(raw="") is False

    def test_images_link_urls_and_punctuation_do_not_inflate_visible_count(self) -> None:
        noise = (
            "![alt text here](https://cdn.example.com/" + "x" * 200 + ".png) "
            "[go](https://example.com/" + "y" * 200 + ") "
            "--- *** ||| !!! "
        ) * 50
        assert count_visible_markdown_chars(noise) == len("go") * 50
        assert _gate(raw=noise) is False


_REFERENCE_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_REFERENCE_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def _count_with_the_reference_patterns(raw_markdown: str) -> int:
    text_only = _REFERENCE_LINK_RE.sub(r"\1", _REFERENCE_IMAGE_RE.sub(" ", raw_markdown))
    return sum(1 for ch in text_only if not ch.isspace() and unicodedata.category(ch)[0] not in ("P", "S", "C", "Z"))


class TestLinkSyntaxScan:
    """Unclosed ``[`` must cost time in proportion to the page; the reference patterns do not (20,000 of them: about 0.9 s)."""

    def test_counts_what_the_reference_patterns_count(self) -> None:
        rng = random.Random(21)
        pieces = ("[", "]", "(", ")", "!", "a", "b", " ", "![", "](", "[x](y)", "![i](j)", "\n", "é", "—")
        for _ in range(20_000):
            text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 16)))
            assert count_visible_markdown_chars(text) == _count_with_the_reference_patterns(text), repr(text)

    @pytest.mark.parametrize(
        "make",
        [lambda n: "[" * n, lambda n: "![" * (n // 2), lambda n: "[a](" * (n // 4), lambda n: "[a](" * (n // 4) + ")"],
        ids=["openers", "image-openers", "links-without-close", "links-closing-at-the-end"],
    )
    def test_time_grows_in_proportion_to_the_page(self, make: Callable[[int], str]) -> None:
        def cpu_seconds(size: int) -> float:
            text = make(size)
            best = float("inf")
            for _ in range(2):
                started = time.process_time()
                count_visible_markdown_chars(text)
                best = min(best, time.process_time() - started)
            return best

        short = cpu_seconds(50_000)
        assert short < 1.0

        assert cpu_seconds(400_000) < 24 * max(short, 0.001)


def test_pipeline_delivers_link_heavy_static_index_page_on_l1_without_reconverting() -> None:
    """man7/Gutenberg 风格静态长目录页在 L1 被剪枝剪空后，由门控复用同一次转换的 raw_markdown 交付。"""
    links = "".join(f'<li><a href="/man/section2/syscall_{i}.html">syscall_entry_{i:04d}</a></li>' for i in range(260))
    html = f"<html><head><title>Man Pages Index</title></head><body><div><ul>{links}</ul></div></body></html>"
    fetch_result = FetchResult(
        html=html,
        url="https://man7.example.org/linux/man-pages/dir_section_2.html",
        status_code=200,
        fetcher_type=FetcherType.HTTP,
    )

    pipeline = ContentPipeline(use_raw_markdown=False)
    doc = pipeline.process(fetch_result)

    assert doc is not None
    assert "syscall_entry_0000" in doc.page_content
    assert "syscall_entry_0259" in doc.page_content
    assert doc.metadata["title"] == "Man Pages Index"


def test_pipeline_delivers_the_whole_front_page_when_pruning_keeps_only_its_lead() -> None:
    """头版：剪枝只留下导语（链接列表被当成导航剪掉）时，导语在前，整页的全部标题紧随其后。"""
    lead = "Markets opened higher on Monday as investors weighed new inflation data and the central bank's latest statement on rates."
    stories = "".join(
        f'<li><a href="/story/{i}">Headline number {i:03d} about something that happened today</a></li>'
        for i in range(80)
    )
    html = (
        "<html><head><title>Front page</title></head><body>"
        f'<article><p>{lead}</p></article><div class="feed"><ul>{stories}</ul></div></body></html>'
    )
    fetch_result = FetchResult(
        html=html, url="https://news.example.org/", status_code=200, fetcher_type=FetcherType.HTTP
    )

    doc = ContentPipeline(use_raw_markdown=False).process(fetch_result)

    assert doc is not None
    content = doc.page_content
    assert content.startswith(lead)
    assert content.index(lead) < content.index("Headline number 000")
    assert "Headline number 079" in content


def test_pipeline_keeps_the_pruned_page_when_pruning_kept_enough_of_it() -> None:
    """正文足够长时，剪枝结果原样交付，导航里的链接不会随整页一起回来。"""
    paragraph = (
        "This paragraph of the article explains one point of the story in plain words that a reader can follow. "
    )
    article = "".join(f"<p>{paragraph}</p>" for _ in range(25))
    sidebar = "".join(f'<li><a href="/s/{i}">SidebarLink_{i:03d} with a few more words</a></li>' for i in range(100))
    html = (
        "<html><head><title>Long article</title></head><body>"
        f"<article>{article}</article><nav><ul>{sidebar}</ul></nav></body></html>"
    )
    fetch_result = FetchResult(
        html=html, url="https://news.example.org/a", status_code=200, fetcher_type=FetcherType.HTTP
    )

    doc = ContentPipeline(use_raw_markdown=False).process(fetch_result)

    assert doc is not None
    assert "explains one point of the story" in doc.page_content
    assert "SidebarLink_" not in doc.page_content


def test_pipeline_does_not_deliver_the_whole_page_of_an_error_status() -> None:
    """非 2xx 的页面即使文字很多，剪枝剪空后也不整页交付（错误页不当正文）。"""
    stories = "".join(f'<li><a href="/story/{i}">Headline number {i:03d} about something</a></li>' for i in range(120))
    html = f"<html><head><title>Oops</title></head><body><div><ul>{stories}</ul></div></body></html>"
    fetch_result = FetchResult(
        html=html, url="https://news.example.org/gone", status_code=404, fetcher_type=FetcherType.HTTP
    )

    assert ContentPipeline(use_raw_markdown=False).process(fetch_result) is None


def test_pipeline_still_rejects_thin_js_shell_on_l1() -> None:
    """薄壳页（无正文）不被误放行，仍返回 None 以便升级或报失败。"""
    shell_html = (
        "<html><head><title>App</title></head><body>"
        "<div id='root'>Loading...</div>"
        + ("<script>window.__DATA__='" + "z" * 500 + "';</script>") * 20
        + "</body></html>"
    )
    fetch_result = FetchResult(
        html=shell_html,
        url="https://spa.example.org/app",
        status_code=200,
        fetcher_type=FetcherType.HTTP,
    )

    assert ContentPipeline(use_raw_markdown=False).process(fetch_result) is None


@pytest.mark.asyncio
async def test_engine_five_consecutive_static_index_fetches_deliver_on_l1() -> None:
    """静态长目录页连续 5 次访问都在 L1 交付，不记录失败。"""
    from unittest.mock import AsyncMock

    from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine

    links = "".join(f'<li><a href="/man/section2/syscall_{i}.html">syscall_entry_{i:04d}</a></li>' for i in range(260))
    html = (
        "<html><head><title>Man Pages Index</title></head>"
        f'<body><div class="index"><ul>{links}</ul></div></body></html>'
    )
    url = "https://man7-g9-gate.example.org/linux/man-pages/dir_section_2.html"

    engine = FetchEngine(allow_private_networks=True)
    engine._http_fetcher.fetch = AsyncMock(  # type: ignore[method-assign]
        return_value=FetchResult(html=html, url=url, status_code=200, fetcher_type=FetcherType.HTTP)
    )
    try:
        for _ in range(5):
            doc = await engine.crawl(url, force_refresh=True)
            assert doc is not None
            assert "syscall_entry_0000" in doc.page_content
    finally:
        await engine.shutdown()
