"""Wiki clip + URL markdown ingress SSOT → publish_raw.

[INPUT]
- pipeline.raw_gate (POS: raw publication gate)
- toolkits.web_fetch (POS: HTML→markdown conversion and the content pruner that yields the fidelity signal)
- ingress.asset_store (POS: wiki/assets hash store)
- ingress.clip_fidelity (POS: clip judgement over raw and pruned Markdown)
- myrm_agent_harness.utils.markdown_links::markdown_links (POS: linear-time Markdown link scan)

[OUTPUT]
- publish_clip_ingress, publish_url_markdown_ingress (POS: clip + URL ingress writers; a refused clip comes back
  with `rejected_reason`, `written=False` and no path)

[POS]
Wiki raw ingress writers. Normalize clip/URL content then call publish_raw. A clip is judged before anything is
stored: an empty or navigation-only page is refused and leaves no trace in the vault. An accepted clip always stores
the raw conversion; the pruned text only feeds the judgement and is discarded.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from myrm_agent_harness.toolkits.web_fetch.processing.markdown_generator import MarkdownGenerator
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.raw_gate import (
    RawConflictPolicy,
    RawGateError,
    RawPublishRequest,
    publish_raw,
)
from myrm_agent_harness.utils.markdown_links import markdown_links

from .asset_store import (
    localize_public_markdown_images,
    rewrite_markdown_asset_refs,
    store_clip_assets,
)
from .clip_fidelity import PRUNE_MAX_HTML_BYTES, evaluate_clip_markdown
from .types import (
    ClipIngressRequest,
    ClipIngressResult,
    ClipMode,
    IngressAssetStats,
    UrlMarkdownIngressRequest,
)

logger = logging.getLogger(__name__)

_TITLE_SLUG_RE = re.compile(r"[^\w\s-]", re.UNICODE)


def _has_markdown_image(text: str) -> bool:
    """Whether ``text`` holds the start of an image, ``![alt](``, closed or not."""
    return next(markdown_links(text, image=True, label_min=0, target_min=None), None) is not None


def _slugify_title(title: str, *, max_len: int = 60) -> str:
    cleaned = _TITLE_SLUG_RE.sub("", title.lower())
    cleaned = re.sub(r"[\s_]+", "-", cleaned).strip("-")
    if not cleaned:
        cleaned = "clip"
    return cleaned[:max_len] or "clip"


def _default_clip_path(source_url: str) -> str:
    month = datetime.now(UTC).strftime("%Y-%m")
    url_hash = hashlib.sha256(source_url.encode()).hexdigest()[:12]
    return f"clips/{month}/web_{url_hash}.md"


def _build_frontmatter(
    *,
    source_url: str,
    title: str,
    clip_mode: ClipMode | None,
    assets_localized: str,
) -> str:
    lines = [
        "---",
        f'source_url: "{source_url.replace(chr(34), "")}"',
        f'title: "{title.replace(chr(34), "")}"',
        f"clipped_at: {datetime.now(UTC).isoformat()}",
    ]
    if clip_mode is not None:
        lines.append(f"clip_mode: {clip_mode.value}")
    lines.append(f"assets_localized: {assets_localized}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def _html_to_markdown(html: str, *, base_url: str, full_page: bool) -> tuple[str, str | None]:
    """Convert clip HTML to its raw Markdown, the only text that is stored, plus the pruned text for the judgement.

    The pruned text exists only for a full-page clip within ``PRUNE_MAX_HTML_BYTES`` (UTF-8); otherwise it is None.
    Lossy decodes are sized with ``replace`` so a stray surrogate cannot fail the size check.
    """
    from myrm_agent_harness.toolkits.web_fetch.processing.content_pruning import ContentPruningFilter

    prune = full_page and len(html.encode("utf-8", "replace")) <= PRUNE_MAX_HTML_BYTES
    generator = MarkdownGenerator(content_filter=ContentPruningFilter() if prune else None)
    result = generator.generate_markdown(html, base_url=base_url)
    fit = (result.fit_markdown or "").strip() if prune else None
    return (result.raw_markdown or "").strip(), fit


def _resolve_relative_path(request: ClipIngressRequest) -> str:
    if request.folder_path.strip():
        folder = WikiStructure._sanitize_path(request.folder_path.strip())
        slug = _slugify_title(request.title)
        return f"{folder}/{slug}.md"
    return _default_clip_path(request.source_url)


def _merge_asset_stats(
    primary: IngressAssetStats,
    secondary: IngressAssetStats,
) -> IngressAssetStats:
    return IngressAssetStats(
        stored=primary.stored + secondary.stored,
        skipped=primary.skipped + secondary.skipped,
        failed=primary.failed + secondary.failed,
    )


def _assets_localized_label(
    asset_stats: IngressAssetStats,
    *,
    had_markdown_refs: bool,
) -> Literal["full", "partial", "remote"]:
    if asset_stats.stored == 0 and not had_markdown_refs:
        return "remote"
    if asset_stats.failed > 0:
        return "partial"
    return "full"


async def publish_clip_ingress(
    structure: WikiStructure,
    request: ClipIngressRequest,
) -> ClipIngressResult:
    structure.ensure_structure()
    rel_path = _resolve_relative_path(request)

    body = request.markdown.strip()
    fit: str | None = None
    if not body and request.html.strip():
        body, fit = await asyncio.to_thread(
            _html_to_markdown,
            request.html,
            base_url=request.source_url,
            full_page=request.clip_mode is ClipMode.FULL_PAGE,
        )
    evaluation = await asyncio.to_thread(evaluate_clip_markdown, body, fit)
    if request.clip_mode is ClipMode.FULL_PAGE:
        logger.info(
            "Clip judged: verdict=%s link_share=%.3f retention=%s",
            evaluation.rejected or "accepted",
            evaluation.link_share,
            "n/a" if evaluation.retention is None else f"{evaluation.retention:.3f}",
        )
    if evaluation.rejected is not None:
        # Nothing is written, no asset is stored: a rejected clip must leave no trace in the vault.
        return ClipIngressResult(
            relative_path="",
            written=False,
            skipped=False,
            conflict=False,
            security_blocked=False,
            rejected_reason=evaluation.rejected,
        )

    url_map, asset_stats = store_clip_assets(structure, request.assets)
    had_refs = _has_markdown_image(body)
    if url_map:
        body = rewrite_markdown_asset_refs(body, url_map, raw_relative=rel_path)

    track_b_body, track_b_stats = await localize_public_markdown_images(
        structure,
        body,
        base_url=request.source_url,
        raw_relative=rel_path,
    )
    body = track_b_body
    asset_stats = _merge_asset_stats(asset_stats, track_b_stats)
    had_refs = had_refs or _has_markdown_image(body)

    localized = _assets_localized_label(asset_stats, had_markdown_refs=had_refs)
    content = (
        _build_frontmatter(
            source_url=request.source_url,
            title=request.title,
            clip_mode=request.clip_mode,
            assets_localized=localized,
        )
        + body
    )

    try:
        result = await publish_raw(
            structure,
            RawPublishRequest(
                relative_path=rel_path,
                content=content,
                conflict_policy=RawConflictPolicy.FAIL,
                replace_source_url=request.source_url,
            ),
            caller="extension",
        )
    except RawGateError as exc:
        if exc.code == "raw_conflict":
            return ClipIngressResult(
                relative_path=rel_path,
                written=False,
                skipped=True,
                conflict=True,
                security_blocked=False,
                assets_localized=localized,
                asset_stats=asset_stats,
            )
        if exc.code == "raw_security_blocked":
            return ClipIngressResult(
                relative_path=rel_path,
                written=False,
                skipped=False,
                conflict=False,
                security_blocked=True,
                assets_localized=localized,
                asset_stats=asset_stats,
            )
        raise

    return ClipIngressResult(
        relative_path=rel_path,
        written=result.written,
        skipped=result.skipped,
        conflict=result.conflict_skipped,
        security_blocked=result.security_blocked,
        assets_localized=localized,
        asset_stats=asset_stats,
        superseded=result.superseded,
        security_redacted=result.security_redacted,
    )


async def publish_url_markdown_ingress(
    structure: WikiStructure,
    request: UrlMarkdownIngressRequest,
    *,
    markdown: str,
) -> ClipIngressResult:
    structure.ensure_structure()
    if request.relative_path.strip():
        rel_path = request.relative_path.strip().replace("\\", "/").lstrip("/")
    else:
        filename = request.filename.strip()
        if not filename:
            filename = f"web_{hashlib.sha256(request.url.encode()).hexdigest()[:12]}.md"
        if not filename.endswith(".md"):
            filename = f"{filename}.md"
        if request.folder_path.strip():
            folder = WikiStructure._sanitize_path(request.folder_path.strip())
            rel_path = f"{folder}/{Path(filename).name}"
        else:
            rel_path = Path(filename).name

    body = markdown
    asset_stats = IngressAssetStats()
    localized: Literal["full", "partial", "remote"] = "remote"
    if request.localize_public_assets:
        body, asset_stats = await localize_public_markdown_images(
            structure,
            body,
            base_url=request.url,
            raw_relative=rel_path,
        )
        localized = _assets_localized_label(asset_stats, had_markdown_refs=_has_markdown_image(markdown))

    title = Path(rel_path).stem
    content = (
        _build_frontmatter(
            source_url=request.url,
            title=title,
            clip_mode=None,
            assets_localized=localized,
        )
        + body
    )

    conflict_policy = request.conflict_policy if request.conflict_policy is not None else RawConflictPolicy.FAIL
    try:
        result = await publish_raw(
            structure,
            RawPublishRequest(
                relative_path=rel_path,
                content=content,
                conflict_policy=conflict_policy,
                supersede_reason=request.supersede_reason,
            ),
            caller=request.caller,
        )
    except RawGateError as exc:
        if exc.code == "raw_conflict":
            return ClipIngressResult(
                relative_path=rel_path,
                written=False,
                skipped=True,
                conflict=True,
                security_blocked=False,
                assets_localized=localized,
                asset_stats=asset_stats,
            )
        if exc.code == "raw_security_blocked":
            return ClipIngressResult(
                relative_path=rel_path,
                written=False,
                skipped=False,
                conflict=False,
                security_blocked=True,
                assets_localized=localized,
                asset_stats=asset_stats,
            )
        raise

    return ClipIngressResult(
        relative_path=rel_path,
        written=result.written,
        skipped=result.skipped,
        conflict=result.conflict_skipped,
        security_blocked=result.security_blocked,
        assets_localized=localized,
        asset_stats=asset_stats,
        superseded=result.superseded,
        security_redacted=result.security_redacted,
    )
