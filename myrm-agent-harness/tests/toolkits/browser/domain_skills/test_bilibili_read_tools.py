"""Bilibili read tools: the DOM track reads cards and comments from a live page; ARIA refs take over when it finds none."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from patchright.async_api import Page, async_playwright

from myrm_agent_harness.toolkits.browser.domain_skills.builtin.bilibili.tools.get_video_comments import (
    get_video_comments,
)
from myrm_agent_harness.toolkits.browser.domain_skills.builtin.bilibili.tools.get_video_feed import get_video_feed

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.session import BrowserSession

_FEED_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"></head><body>
  <div class="bili-video-card">
    <a href="https://www.bilibili.com/video/BV1aa411c7aa">
      <h3 class="bili-video-card__info--tit" title="First video title">First video title</h3>
    </a>
    <span class="bili-video-card__info--author">UP A</span>
    <span class="bili-video-card__stats--item">12.3万</span>
    <span class="bili-video-card__stats--item">456</span>
  </div>
  <div class="bili-video-card">
    <a href="https://www.bilibili.com/video/BV1bb411c7bb">
      <h3 class="bili-video-card__info--tit" title="Second video title">Second video title</h3>
    </a>
    <span class="bili-video-card__info--author">UP B</span>
    <span class="bili-video-card__stats--item">7890</span>
    <span class="bili-video-card__stats--item">12</span>
  </div>
</body></html>
"""

_COMMENTS_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"></head><body>
  <div class="reply-item">
    <div class="user-name">alice</div>
    <div class="reply-content">first comment text</div>
    <span class="reply-like">88</span>
    <span class="reply-time">2026-12-01</span>
  </div>
  <div class="reply-item">
    <div class="user-name">bob</div>
    <div class="reply-content">second comment text</div>
    <span class="reply-like">3</span>
    <span class="reply-time">2026-12-02</span>
  </div>
</body></html>
"""


class _FakeSession:
    """The BrowserSession members the bilibili read tools call, over an optional live page and fixed refs."""

    def __init__(self, page: Page | None, refs: dict[str, SimpleNamespace] | None = None) -> None:
        self._page = page
        self._refs = refs or {}

    def get_active_page(self) -> Page:
        if self._page is None:
            raise RuntimeError("No active tab")
        return self._page

    def get_all_refs(self) -> dict[str, SimpleNamespace]:
        return self._refs

    async def snapshot(self) -> None:
        return None

    async def extract_text(self, max_length: int = 0) -> str:
        return ""


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_feed_dom_track_reads_cards_from_a_live_page() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(_FEED_HTML)
            session = cast("BrowserSession", _FakeSession(page))
            videos = json.loads(await get_video_feed(session, {"max_items": 10}))
        finally:
            await browser.close()

    assert videos == [
        {
            "title": "First video title",
            "author": "UP A",
            "play_count": "12.3万",
            "danmaku": "456",
            "url": "https://www.bilibili.com/video/BV1aa411c7aa",
        },
        {
            "title": "Second video title",
            "author": "UP B",
            "play_count": "7890",
            "danmaku": "12",
            "url": "https://www.bilibili.com/video/BV1bb411c7bb",
        },
    ]


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_comments_dom_track_reads_user_likes_and_time_from_a_live_page() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(_COMMENTS_HTML)
            session = cast("BrowserSession", _FakeSession(page))
            comments = json.loads(await get_video_comments(session, {"max_comments": 10}))
        finally:
            await browser.close()

    assert comments == [
        {"user": "alice", "comment": "first comment text", "like_count": "88", "time": "2026-12-01"},
        {"user": "bob", "comment": "second comment text", "like_count": "3", "time": "2026-12-02"},
    ]


@pytest.mark.asyncio
async def test_feed_falls_back_to_aria_refs_when_no_dom_card_matches() -> None:
    refs = {"e7": SimpleNamespace(role="link", name="【UP主】测试视频标题 观看 1万")}
    session = cast("BrowserSession", _FakeSession(None, refs))

    assert json.loads(await get_video_feed(session, {})) == [
        {
            "title": "【UP主】测试视频标题 观看 1万",
            "author": "",
            "play_count": "",
            "danmaku": "",
            "url": "",
            "ref": "e7",
        }
    ]


@pytest.mark.asyncio
async def test_comments_fall_back_to_aria_refs_when_no_dom_comment_matches() -> None:
    refs = {"e9": SimpleNamespace(role="article", name="回复 这是一条足够长的评论内容 点赞 3")}
    session = cast("BrowserSession", _FakeSession(None, refs))

    assert json.loads(await get_video_comments(session, {})) == [
        {"user": "", "comment": "回复 这是一条足够长的评论内容 点赞 3", "like_count": "", "time": "", "ref": "e9"}
    ]
