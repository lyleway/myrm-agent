"""browser_snapshot tool for ARIA tree capture.

[INPUT]
- common::mark_untrusted (POS: unified browser output security boundary; credential redaction + untrusted-content wrapping)
- session.browser_session::BrowserSession (POS: browser session aggregate root; snapshot + extractor visual content detection)

[OUTPUT]
- create_snapshot_tool: Create browser_snapshot tool bound to session.

[POS]
browser_snapshot tool for ARIA tree capture. Auto-detects canvas/rich-editor visual content via
Extractor.detect_significant_visual_content() and appends [VISUAL_CONTENT_DETECTED] hint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from langchain.tools import tool
from pydantic import BaseModel, Field

from .common import mark_untrusted

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

    from ..session import BrowserSession


def create_snapshot_tool(session: BrowserSession) -> BaseTool:
    """Create browser_snapshot tool bound to session."""

    class SnapshotInput(BaseModel):
        scope: str = Field(
            default="content",
            description="Which elements get a ref (the page text is shown in every scope): "
            "'interactive' (buttons/links/inputs), "
            "'content-only' (headings/cells/articles/images/code blocks; buttons and links get no ref), "
            "'content' (default: interactive + content elements), "
            "'full' (all elements including structural). "
            "Use 'interactive' for action planning.",
        )
        compact: bool = Field(
            default=False,
            description="Compact format: leaves out the lines that carry no name, text or ref "
            "(structural wrappers), keeping the nesting of the rest. "
            "Recommended for large pages to keep context concise.",
        )
        selector: str = Field(
            default="",
            description="CSS selector to scope snapshot to a specific page region (e.g. 'main', '#login-form', '.content'). "
            "Empty string captures the full page. Automatically skips iframes when set.",
        )
        max_tokens: int = Field(
            default=0,
            description="Truncate output to this token budget (0 = unlimited). "
            "Set 1500-2000 for extremely long pages. Prefer using 'selector' or 'compact' first.",
        )
        diff: bool = Field(
            default=True,
            description="Semantic diff returning only elements changed since last snapshot. "
            "First call returns full content. Automatically resets on navigation. "
            "Set False to force a full snapshot (e.g. after major page transitions).",
        )
        include_iframes: bool = Field(
            default=True,
            description="Include iframe content (auto-traverses all iframes). "
            "Disable to leave iframe content out of the snapshot. Automatically disabled when selector is set.",
        )
        max_depth: int | None = Field(
            default=None,
            description="Limit ARIA tree depth (e.g. max_depth=3 for deep e-commerce/feed pages). "
            "Omit for unlimited depth.",
        )

    @tool("browser_snapshot_tool", args_schema=SnapshotInput)
    async def browser_snapshot(
        scope: str = "content",
        compact: bool = False,
        selector: str = "",
        max_tokens: int = 0,
        diff: bool = True,
        include_iframes: bool = True,
        max_depth: int | None = None,
    ) -> str:
        """Get the ARIA accessibility tree of the current page (including iframes).

        Each interactive/content element is listed with its role, name and ref, e.g. `button "Delete" [ref=e16]`.
        Pass a ref to browser_interact_tool exactly as shown, prefix included (`e16`, `f2e5`).
        `[blocked]` marks an element that an open dialog or overlay covers; it has no ref until that layer is closed.
        ALWAYS call this tool to inspect the page before using browser_interact_tool.
        A pending JavaScript dialog appears at the top if present.
        """
        result = await session.snapshot(
            scope=scope,
            compact=compact,
            selector=selector,
            max_tokens=max_tokens,
            diff=diff,
            include_iframes=include_iframes,
            max_depth=max_depth,
        )

        # Dialog awareness: prepend pending/recent dialog info
        dialog_msg = ""
        try:
            dialog_info = session._dialog_manager.format_for_snapshot()
            if dialog_info:
                dialog_msg = dialog_info + "\n\n"
        except Exception:
            pass

        # Visual content detection: hint agent to use coordinate mode
        visual_hint = ""
        try:
            if session._extractor and await session._extractor.detect_significant_visual_content():
                visual_hint = (
                    "\n[VISUAL_CONTENT_DETECTED: This page contains canvas/rich-editor content (e.g. Google Docs, "
                    "Figma, Sheets). DOM refs may not map to visible elements. Prefer using screenshot + coordinate "
                    "interactions (browser_interact with x/y parameters) for accurate targeting.]\n\n"
                )
        except Exception:
            pass

        return mark_untrusted(dialog_msg + visual_hint + result.aria_tree)

    return browser_snapshot
