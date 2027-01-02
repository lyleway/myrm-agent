"""Viewport, dialog, and misc page-level helpers for BrowserSession.

[INPUT]
- session.extractor::_PDF_HEADER_TEMPLATE, _PDF_FOOTER_TEMPLATE, _PDF_MARGIN (POS: PDF metadata templates)
- domain_filter.agent_world::agent_world_expression (POS: puts the context's domain allowlist and the saved-login origin check ahead of the agent's JavaScript)
- core.security.credential_vault::get_global_credential_vault (POS: the origins saved logins are bound to)
- core.security.audit::record_decision (POS: audit entry for a refused script)
- session.credential_target::scripting_refusal (POS: the refusal text for a bound page)
- session.storage_state::origin_of (POS: the origin of the active page)
- session.session_host::SessionHost (POS: typed host contract the mixin builds on)

[OUTPUT]
- BrowserSessionPageMixin: evaluate (the agent's JavaScript, run under the context's domain allowlist, and refused on a page of a website a saved login is bound to), navigation helpers, PDF to temp path, viewport, load state, dialogs.

[POS]
Viewport, dialog, and misc page-level helpers for BrowserSession.
"""

from __future__ import annotations

import logging
import secrets
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.audit import record_decision
from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault
from myrm_agent_harness.toolkits.browser.domain_filter.agent_world import agent_world_expression
from myrm_agent_harness.toolkits.browser.session.credential_target import scripting_refusal
from myrm_agent_harness.toolkits.browser.session.extractor import (
    _PDF_FOOTER_TEMPLATE,
    _PDF_HEADER_TEMPLATE,
    _PDF_MARGIN,
)
from myrm_agent_harness.toolkits.browser.session.session_host import SessionHost
from myrm_agent_harness.toolkits.browser.session.storage_state import origin_of

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)


def _refuse_scripting() -> str:
    """Audit and answer the refusal of the agent's JavaScript on a page of a website a saved login is bound to."""
    record_decision(
        "browser_manage_tool",
        "CREDENTIAL_EVAL_DENY",
        "JavaScript refused on a page of a website a saved login is bound to",
    )
    return scripting_refusal()


class BrowserSessionPageMixin(SessionHost):
    """evaluate, navigation helpers, PDF to temp path, viewport, load state, dialogs."""

    def get_active_page(self) -> Page:
        """Return the active page.

        Delegates to the tab controller so callers never reach into private
        internals. Raises RuntimeError when no tab is active.
        """
        return self._tab_controller.get_active_page()

    async def evaluate(self, expression: str) -> str:
        """Run the agent's JavaScript in the active page, under the context's domain allowlist when it has one.

        A page of a website a saved login is bound to is never scripted, since its fields may hold the secret. The page
        is checked before the approval guard, so a refused script is not put to the user, and again inside the page in
        the same evaluation that runs the script: a navigation onto such a website while the guard waits cannot run it.
        """
        if hasattr(self, "_ensure_not_user_takeover"):
            await self._ensure_not_user_takeover()
        await self._ensure_components()

        bound = get_global_credential_vault().bound_origins()
        if origin_of(self._tab_controller.get_active_page().url) in bound:
            return _refuse_scripting()

        from myrm_agent_harness.toolkits.browser.tools.semantic_dom_hitl import enforce_js_eval_guard

        blocked = await enforce_js_eval_guard(
            session=self,
            tool_name="browser_manage_tool",
            expression=expression,
        )
        if blocked is not None:
            return blocked

        page = self._tab_controller.get_active_page()
        refusal_token = secrets.token_hex(16)
        result = await page.evaluate(
            agent_world_expression(page.context, expression, refused_origins=bound, refusal_token=refusal_token)
        )
        if result == refusal_token:
            return _refuse_scripting()
        logger.info("BrowserSession: evaluated JS expression")
        return str(result)

    async def go_back(self) -> str:
        """Go back one page"""
        if hasattr(self, "_ensure_not_user_takeover"):
            await self._ensure_not_user_takeover()
        await self._ensure_components()
        navigator = self._require_navigator()

        await navigator.back()
        return "Navigated back"

    async def go_forward(self) -> str:
        """Go forward one page"""
        if hasattr(self, "_ensure_not_user_takeover"):
            await self._ensure_not_user_takeover()
        await self._ensure_components()
        navigator = self._require_navigator()

        await navigator.forward()
        return "Navigated forward"

    async def save_pdf(self, *, include_metadata: bool = True) -> str:
        """Export current page as PDF with metadata header/footer and background."""
        await self._ensure_components()
        page = self._tab_controller.get_active_page()

        pdf_path = Path(tempfile.gettempdir()) / f"page_{self.get_active_tab_id()}.pdf"
        if include_metadata:
            await page.pdf(
                path=str(pdf_path),
                print_background=True,
                display_header_footer=True,
                header_template=_PDF_HEADER_TEMPLATE,
                footer_template=_PDF_FOOTER_TEMPLATE,
                margin=_PDF_MARGIN,
            )
        else:
            await page.pdf(path=str(pdf_path), print_background=True)
        logger.info("BrowserSession: saved PDF to %s", pdf_path)
        return f"Saved PDF to {pdf_path}"

    async def resize(self, width: int, height: int) -> str:
        """Resize viewport"""
        await self._ensure_components()
        page = self._tab_controller.get_active_page()

        await page.set_viewport_size({"width": width, "height": height})
        logger.info("BrowserSession: resized viewport to %dx%d", width, height)
        return f"Resized viewport to {width}x{height}"

    async def emulate_device(self, device: str) -> str:
        """Emulate a mobile device (UA/viewport/DPR/touch) on the active page.

        Delegates to the session-level DeviceEmulator which holds the CDP
        session lifecycle; the available device names come from the curated
        registry in ``pool/device_profiles.py``.
        """
        await self._ensure_components()
        page = self._tab_controller.get_active_page()
        return await self._device_emulator.emulate(device, page)

    def list_emulatable_devices(self) -> list[str]:
        """Return the sorted list of device names available for emulation."""
        return self._device_emulator.list_devices()

    async def wait_for_load(self) -> str:
        """Wait for page load completion"""
        await self._ensure_components()
        page = self._tab_controller.get_active_page()

        await page.wait_for_load_state("networkidle", timeout=10_000)
        logger.info("BrowserSession: page load completed")
        return "Page load completed"

    async def set_dialog_response(self, accept: bool, prompt_text: str = "") -> str:
        """Respond to a pending dialog (WAIT_FOR_AGENT mode) or confirm action.

        In WAIT_FOR_AGENT mode: responds to the currently pending dialog.
        In other modes: logs intent (dialogs are already handled automatically).
        """
        await self._ensure_components()
        return await self._dialog_manager.respond(accept, prompt_text)
