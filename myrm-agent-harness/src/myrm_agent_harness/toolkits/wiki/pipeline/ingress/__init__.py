"""Wiki raw ingress (browser clip + URL markdown assets).

[INPUT]
- .publish::publish_clip_ingress, publish_url_markdown_ingress (POS: clip + URL ingress writers)
- .types::ClipAssetInput, ClipIngressRequest, ClipIngressResult, ClipMode, ClipRejectReason, MediaIngressRequest, UrlMarkdownIngressRequest, VideoUrlIngressRequest (POS: request/result contracts)
- .video_ingress::publish_media_ingress, publish_video_url_ingress, VideoTranscriptUnavailableError (POS: media and video ingress)
- .wikiignore::load_wikiignore_patterns, path_matches_wikiignore, wikiignore_path (POS: ignore rule checks)

[OUTPUT]
- publish_clip_ingress, publish_url_markdown_ingress, publish_video_url_ingress, publish_media_ingress, ClipIngressRequest, ClipIngressResult
- ClipRejectReason: why a clip was refused before it reached the vault (the `rejected_reason` of a ClipIngressResult)
- VideoTranscriptUnavailableError: a video URL that yields no readable subtitles

[POS]
Wiki raw ingress 模块入口。提供浏览器剪藏、网页 Markdown 抓取及多媒体转录的原始入库门面。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish import (
        publish_clip_ingress,
        publish_url_markdown_ingress,
    )
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.types import (
        ClipAssetInput,
        ClipIngressRequest,
        ClipIngressResult,
        ClipMode,
        ClipRejectReason,
        MediaIngressRequest,
        MediaKeyframe,
        MediaTranscriptSegment,
        UrlMarkdownIngressRequest,
        VideoUrlIngressRequest,
    )
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.video_ingress import (
        VideoTranscriptUnavailableError,
        adaptive_merge_segments,
        format_timestamp,
        publish_media_ingress,
        publish_video_url_ingress,
    )
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.wikiignore import (
        load_wikiignore_patterns,
        path_matches_wikiignore,
        wikiignore_path,
        write_wikiignore_patterns,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "ClipAssetInput": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "ClipAssetInput"),
    "ClipIngressRequest": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "ClipIngressRequest"),
    "ClipIngressResult": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "ClipIngressResult"),
    "ClipMode": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "ClipMode"),
    "ClipRejectReason": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "ClipRejectReason"),
    "MediaIngressRequest": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "MediaIngressRequest"),
    "MediaKeyframe": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "MediaKeyframe"),
    "MediaTranscriptSegment": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "MediaTranscriptSegment"),
    "UrlMarkdownIngressRequest": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "UrlMarkdownIngressRequest"),
    "VideoTranscriptUnavailableError": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.video_ingress", "VideoTranscriptUnavailableError"),
    "VideoUrlIngressRequest": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.types", "VideoUrlIngressRequest"),
    "adaptive_merge_segments": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.video_ingress", "adaptive_merge_segments"),
    "format_timestamp": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.video_ingress", "format_timestamp"),
    "load_wikiignore_patterns": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.wikiignore", "load_wikiignore_patterns"),
    "path_matches_wikiignore": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.wikiignore", "path_matches_wikiignore"),
    "publish_clip_ingress": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish", "publish_clip_ingress"),
    "publish_media_ingress": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.video_ingress", "publish_media_ingress"),
    "publish_url_markdown_ingress": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish", "publish_url_markdown_ingress"),
    "publish_video_url_ingress": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.video_ingress", "publish_video_url_ingress"),
    "wikiignore_path": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.wikiignore", "wikiignore_path"),
    "write_wikiignore_patterns": ("myrm_agent_harness.toolkits.wiki.pipeline.ingress.wikiignore", "write_wikiignore_patterns"),
}

__all__ = [
    "ClipAssetInput",
    "ClipIngressRequest",
    "ClipIngressResult",
    "ClipMode",
    "ClipRejectReason",
    "MediaIngressRequest",
    "MediaKeyframe",
    "MediaTranscriptSegment",
    "UrlMarkdownIngressRequest",
    "VideoTranscriptUnavailableError",
    "VideoUrlIngressRequest",
    "adaptive_merge_segments",
    "format_timestamp",
    "load_wikiignore_patterns",
    "path_matches_wikiignore",
    "publish_clip_ingress",
    "publish_media_ingress",
    "publish_url_markdown_ingress",
    "publish_video_url_ingress",
    "wikiignore_path",
    "write_wikiignore_patterns",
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
