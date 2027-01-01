"""Static registry of the builtin domain tools.

[INPUT]
- bilibili, douyin, x_com, xiaohongshu tool modules (POS: one async callable per (skill_id, tool_name))
- myrm_agent_harness.toolkits.browser.session::BrowserSession (POS: typing only)

[OUTPUT]
- DomainToolFn: Signature shared by every builtin domain tool.
- BUILTIN_DOMAIN_TOOLS: The only source of runnable domain code, keyed by (skill_id, tool_name).

[POS]
Executable layer of the builtin domain skills. Each tool is an explicit import, so the runnable set is fixed at
import time and reviewable in this one file; nothing is loaded from the filesystem at runtime.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Final

from .bilibili.tools.export_data import export_data as bilibili_export_data
from .bilibili.tools.get_video_comments import get_video_comments as bilibili_get_video_comments
from .bilibili.tools.get_video_feed import get_video_feed as bilibili_get_video_feed
from .douyin.tools.get_video_feed import get_video_feed as douyin_get_video_feed
from .x_com.tools.get_timeline_posts import get_timeline_posts as x_com_get_timeline_posts
from .xiaohongshu.tools.get_note_feed import get_note_feed as xiaohongshu_get_note_feed

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.session import BrowserSession

type DomainToolFn = Callable[[BrowserSession, dict[str, str | int]], Awaitable[str]]

BUILTIN_DOMAIN_TOOLS: Final[dict[tuple[str, str], DomainToolFn]] = {
    ("bilibili", "get_video_feed"): bilibili_get_video_feed,
    ("bilibili", "get_video_comments"): bilibili_get_video_comments,
    ("bilibili", "export_data"): bilibili_export_data,
    ("douyin", "get_video_feed"): douyin_get_video_feed,
    ("x-com", "get_timeline_posts"): x_com_get_timeline_posts,
    ("xiaohongshu", "get_note_feed"): xiaohongshu_get_note_feed,
}
