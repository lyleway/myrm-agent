"""LangChain tools for interactive browser automation.

Eight semantically grouped tools covering browser capabilities:
- browser_navigate — open a URL
- browser_inspect  — analyze page structure quickly (lightweight metadata, ~15ms, ~100 tokens)
- browser_snapshot — perceive the page via ARIA accessibility tree (with diff, scope, compact)
- browser_interact — act on elements by ref (15 actions: click, dblclick, type, fill, fill_credential, press, hover, focus, select, scroll, scroll_to_bottom, upload_file, drag, check, uncheck)
- browser_extract  — get page text, screenshot, media URLs, or diff screenshot (5 modes: text, screenshot, media, diff_fast, diff_accurate)
- browser_manage   — tabs, JS eval, history, dialogs, PDF, resize, session vault, recording, downloads, domain tools
- browser_execute_script_tool — execute a Python script for batch browser actions using Code-as-Action paradigm
- browser_ask_human — request user takeover when automation is insufficient (2FA, payment, MFA)

Screenshot Diff Features:
- Fast strategy: dHash perceptual hash (~2ms), ideal for quick change detection
- Accurate strategy: Canvas API pixel-level comparison (~100ms), with YIQ color space and anti-aliasing detection
- Auto strategy: automatically selects based on image size (<800x600 → accurate, ≥800x600 → fast)
- Configurable parameters: similarity_threshold, color_tolerance, mismatch_threshold, include_aa


[INPUT]
- session::BrowserSession (POS: session manager, based on SOLID principles)
- langchain.tools::tool (POS: LangChain tool decorator)
- cancel_boundary::apply_cancel_boundary (POS: cancel-aware execution boundary for the browser tools)
- user_control_gate::apply_browser_user_control_gate (POS: makes the browser tools wait while a person drives the browser)

[OUTPUT]
- create_browser_tools: factory function, binds BrowserSession and returns 8 cancel-aware, user-control-gated LangChain tools
- ScriptStepPolicy: the permission each step of a browser script is judged under, as its standalone tool would be judged

[POS]
API layer of the browser toolkit. Maps BrowserSession capabilities to 8 LangChain @tool functions,
loaded on-demand by the Agent runtime. Thin layer: every tool call additionally runs behind the cancel
boundary, so stopping a run releases the browser even while a driver call is stuck, and behind the
user-control gate, so no tool touches the page while a person drives it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .cancel_boundary import apply_cancel_boundary
from .common import mark_untrusted
from .execute_script import create_execute_script_tool
from .extract import create_extract_tool
from .inspect import create_inspect_tool
from .interact import create_interact_tool
from .manage import create_manage_tool
from .navigate import create_navigate_tool
from .script_runtime import ScriptStepPolicy, refuse_every_step
from .snapshot import create_snapshot_tool
from .takeover import create_takeover_tool
from .user_control_gate import apply_browser_user_control_gate

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

    from ..session import BrowserSession

__all__ = ["ScriptStepPolicy", "create_browser_tools", "mark_untrusted"]


def create_browser_tools(
    session: BrowserSession, *, step_policy: ScriptStepPolicy = refuse_every_step
) -> list[BaseTool]:
    """Create the 8 browser tools bound to *session*.

    Args:
        session: BrowserSession instance
        step_policy: judges each step a browser script takes; by default every step is refused

    Returns:
        List of 8 LangChain tools
    """
    tools = [
        create_navigate_tool(session),
        create_inspect_tool(session),
        create_snapshot_tool(session),
        create_interact_tool(session),
        create_extract_tool(session),
        create_manage_tool(session),
        create_execute_script_tool(session, step_policy=step_policy),
        create_takeover_tool(session),
    ]
    # The gate sits inside the cancel boundary so that stopping a run also ends a tool waiting for the person.
    return apply_cancel_boundary(apply_browser_user_control_gate(tools, session), session)
