"""Snapshot generation: the page capture plus the semantic diff against the previous one.


[INPUT]
- patchright.async_api::Page (POS: Patchright page instance)
- snapshot::capture_page_snapshot, SnapshotMeta (POS: the one page-level capture; snapshot metadata)
- session.snapshot_diff::SnapshotDiffEngine (POS: semantic diff)
- session.snapshot_suggestion::generate_snapshot_suggestion (POS: heuristic token suggestions for large snapshots)
- utils.event_utils::dispatch_custom_event (POS: the one emitter of named custom events on the run's stream)

[OUTPUT]
- SnapshotManager: snapshot generation manager
- SnapshotResult: defined in `snapshot_result.py`; this module's `__all__` also exports it

[POS]
Snapshot generation manager. Responsibilities:
1. ARIA snapshot generation (one `capture_page_snapshot` call per snapshot; no per-frame state, no cache)
2. Diff baseline management (delegates to SnapshotDiffEngine)
3. Token-related parameters (compact/selector/max_tokens) and the notice when the budget cut the tree
4. Parameter orchestration

Single responsibility: only handles snapshot business logic; does not handle navigation, interaction, extraction, etc.
The refs of a capture are the browser's own, so the same element keeps its ref from one snapshot to the next.
"""

from __future__ import annotations

import asyncio
import logging
from types import MappingProxyType
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.browser.snapshot import SnapshotMeta, capture_page_snapshot

from .snapshot_diff import DiffOutput, SnapshotDiffEngine
from .snapshot_result import SnapshotResult
from .snapshot_suggestion import generate_snapshot_suggestion

__all__ = ["SnapshotManager", "SnapshotResult"]

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

_ESTIMATED_CHARS_PER_TOKEN = 4
_TRUNCATION_NOTICE_TEXT = "Warning: The ARIA snapshot was intelligently truncated to fit within context limits."


def _consume_background_exception(task: asyncio.Task[None]) -> None:
    """Consume a notice task's exception so it doesn't surface as "exception was never retrieved" (e.g. when the
    page or browser is already closed)."""
    if not task.cancelled() and (exc := task.exception()) is not None:
        logger.warning("Background snapshot event dispatch failed: %s", exc)


class SnapshotManager:
    """Snapshot generation manager — single responsibility.

    Responsibilities:
    1. ARIA snapshot generation (`capture_page_snapshot`)
    2. Diff baseline maintenance (delegated to SnapshotDiffEngine)
    3. compact/selector/max_tokens output shaping

    Not involved: navigation, interaction, extraction business logic.
    """

    def __init__(self, page: Page):
        """Initialize SnapshotManager.

        Args:
            page: Patchright Page instance.
        """
        self._page = page
        self._diff = SnapshotDiffEngine()
        self._notice_tasks: set[asyncio.Task[None]] = set()

    async def get_snapshot(
        self,
        scope: str = "content",
        compact: bool = False,
        selector: str = "",
        max_tokens: int = 0,
        diff: bool = True,
        include_iframes: bool = True,
        max_depth: int | None = None,
        include_bbox: bool = False,
        update_baseline: bool = True,
    ) -> SnapshotResult:
        """Generate an ARIA snapshot (including iframe traversal).

        Args:
            scope: Snapshot scope (interactive/content/full).
            compact: Compact format (leaves out the lines that carry no name, text or ref).
            selector: CSS selector (scopes the range; skips iframes when set).
            max_tokens: Token budget (0 = unlimited).
            diff: Enable semantic-aware diff.
            include_iframes: Include iframe content (auto-traverses all iframes).
            max_depth: Levels to keep below the root of the snapshot, 1 being its direct children (None = unlimited).
            include_bbox: Collect bbox data (auto-enabled in debug mode).
            update_baseline: Record this tree as the next diff baseline. Internal
                previews (navigation summary, inspector refresh) pass False so they
                never pollute the user-facing diff state.

        Returns:
            SnapshotResult containing the ARIA tree and refs (the browser's own: e16, f2e5, ...).
        """
        capture = await capture_page_snapshot(
            self._page,
            scope=scope,
            compact=compact,
            selector=selector,
            max_depth=max_depth,
            include_bbox=include_bbox,
            include_iframes=include_iframes,
            max_tokens=max_tokens if not diff else 0,  # Only truncate the full tree if we aren't doing a semantic diff
        )
        if capture.truncated:
            self._notify_truncated()
        aria_tree, refs = capture.tree, capture.refs

        meta = SnapshotMeta(
            ref_count=len(refs),
            estimated_tokens=len(aria_tree) // _ESTIMATED_CHARS_PER_TOKEN,
        )

        suggestion = generate_snapshot_suggestion(
            ref_count=meta.ref_count,
            estimated_tokens=meta.estimated_tokens,
            current_compact=compact,
            current_selector=selector,
        )

        original_tree = aria_tree
        diff_output: DiffOutput | None = None
        is_diff_output = diff and self._diff.has_baseline()
        if is_diff_output:
            diff_output = self._diff.compute_diff(original_tree, refs, max_tokens, _ESTIMATED_CHARS_PER_TOKEN)
            aria_tree = diff_output.diff_text

        if update_baseline:
            self._diff.update_baseline(original_tree, refs)

        if suggestion:
            aria_tree = f" Optimization tip: {suggestion}\n\n{aria_tree}"

        return SnapshotResult(
            aria_tree=aria_tree,
            refs=MappingProxyType(refs),
            meta=meta,
            is_incremental=is_diff_output and not (diff_output is not None and diff_output.is_fallback_full),
            diff_output=diff_output,
            blocked=MappingProxyType(capture.blocked),
            document=capture.document,
            reach=capture.reach,
        )

    def _notify_truncated(self) -> None:
        """Tell the user the snapshot was cut to the token budget; best-effort, never delays the snapshot."""
        from myrm_agent_harness.utils.event_utils import dispatch_custom_event

        notice = {
            "step_key": "ux_warning_truncated",
            "status": "warning",
            "items": [{"text": _TRUNCATION_NOTICE_TEXT}],
            "metadata": {"type": "aria_truncation"},
        }
        task = asyncio.create_task(dispatch_custom_event("agent_status", notice))
        self._notice_tasks.add(task)
        task.add_done_callback(self._notice_tasks.discard)
        task.add_done_callback(_consume_background_exception)

    def reset_diff_baseline(self) -> None:
        """Reset the diff baseline (call after navigation)."""
        self._diff.reset()

    @property
    def stats(self) -> dict[str, object]:
        """Get statistics information (for monitoring)."""
        return {"has_baseline": self._diff.has_baseline()}
