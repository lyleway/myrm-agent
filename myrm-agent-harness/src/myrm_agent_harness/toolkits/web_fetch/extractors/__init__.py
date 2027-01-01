"""Third-party content extractors (fast-path, no browser required).

Aggregates the WeChat / YouTube / X extractors behind
``toolkits.web_fetch.extractors``. Each extractor owns parsing for a single
source and is used as a fast-path by the FetchEngine before the general HTTP
read.

[INPUT]
- (none)

[OUTPUT]
- extract_weixin_article / is_weixin_article_url / get_weixin_request_headers / WEIXIN_BODY_TRUNCATED_MARKER
- extract_x_post / is_x_url
- extract_youtube_transcript / is_youtube_url
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor import (
        WEIXIN_BODY_TRUNCATED_MARKER,
        extract_weixin_article,
        get_weixin_request_headers,
        is_weixin_article_url,
    )
    from myrm_agent_harness.toolkits.web_fetch.extractors.x_extractor import extract_x_post, is_x_url
    from myrm_agent_harness.toolkits.web_fetch.extractors.youtube_extractor import (
        extract_youtube_transcript,
        is_youtube_url,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "WEIXIN_BODY_TRUNCATED_MARKER": ("myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor", "WEIXIN_BODY_TRUNCATED_MARKER"),
    "extract_weixin_article": ("myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor", "extract_weixin_article"),
    "extract_x_post": ("myrm_agent_harness.toolkits.web_fetch.extractors.x_extractor", "extract_x_post"),
    "extract_youtube_transcript": ("myrm_agent_harness.toolkits.web_fetch.extractors.youtube_extractor", "extract_youtube_transcript"),
    "get_weixin_request_headers": ("myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor", "get_weixin_request_headers"),
    "is_weixin_article_url": ("myrm_agent_harness.toolkits.web_fetch.extractors.weixin_extractor", "is_weixin_article_url"),
    "is_x_url": ("myrm_agent_harness.toolkits.web_fetch.extractors.x_extractor", "is_x_url"),
    "is_youtube_url": ("myrm_agent_harness.toolkits.web_fetch.extractors.youtube_extractor", "is_youtube_url"),
}

__all__ = [
    "WEIXIN_BODY_TRUNCATED_MARKER",
    "extract_weixin_article",
    "extract_x_post",
    "extract_youtube_transcript",
    "get_weixin_request_headers",
    "is_weixin_article_url",
    "is_x_url",
    "is_youtube_url",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
