"""Coordinate-based (Visual Mode) interactions for the Interactor.

[INPUT]
- pool.humanize_config::HumanizeConfig (POS: humanization parameters of the interaction layer)
- session.humanize::bezier_move, click_delay, type_delay (POS: humanized delay, Bézier mouse, and wheel-burst scroll helpers)
- session.interactor_scroll_mixin::ScrollHumanizeMixin (POS: humanized wheel-input scrolling behaviors)
- session.viewport::page_viewport_size (POS: the area a coordinate may point at)
- wait::settle_after_action, capped_note (POS: the wait an interaction ends with: the requests the action started, within a cap; the note for a wait that hit it)

[OUTPUT]
- CoordInteractMixin: coordinate-based interaction manager — click/dblclick/type/
  press/hover/scroll/drag at explicit viewport coordinates for canvas/rich-editor pages

[POS]
Coordinate interaction behaviors mixed into Interactor. Executes 7 actions at
viewport positions (click/dblclick/type/press/hover/scroll/drag) with the same
humanization stack as ref interactions (Gaussian delays, Bézier trajectory in
CAREFUL mode) and viewport-bounds validation before any dispatch. Used for
canvas/rich-editor pages (Google Docs, Figma, Sheets) where DOM refs do not map
to visible elements.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.browser.session.humanize import (
    bezier_move,
    click_delay,
    type_delay,
)
from myrm_agent_harness.toolkits.browser.session.viewport import page_viewport_size
from myrm_agent_harness.toolkits.browser.wait import capped_note, settle_after_action

if TYPE_CHECKING:
    from patchright.async_api import Page

    from myrm_agent_harness.toolkits.browser.pool.humanize_config import HumanizeConfig
    from myrm_agent_harness.toolkits.browser.session.ref_table import RefTable


class CoordInteractMixin:
    """Coordinate-based interaction — Visual Mode actions at viewport positions."""

    _COORD_ACTIONS = frozenset({"click", "dblclick", "type", "press", "hover", "scroll", "drag"})

    # Provided by Interactor and ScrollHumanizeMixin; declared so the mixin type-checks on its own.
    _page: Page
    _humanize: HumanizeConfig
    _table: RefTable
    _mouse_x: float
    _mouse_y: float

    if TYPE_CHECKING:

        async def _scroll_with_report(self, x: float, y: float, delta: int, suffix: str) -> str: ...

    async def _settle_note(self) -> str:
        """Wait for the requests the action started; the note its answer ends with when the wait hit its cap."""
        return capped_note(await settle_after_action(self._page))

    async def interact_at(
        self,
        action: str,
        x: float,
        y: float,
        text: str = "",
        target_x: float | None = None,
        target_y: float | None = None,
    ) -> str:
        """Execute a coordinate-based interaction at viewport position (x, y).

        Used for canvas/rich-editor pages (Google Docs, Figma, Sheets) where
        DOM refs do not map to visible elements.

        Args:
            action: One of click/dblclick/type/press/hover/scroll/drag.
            x: Viewport X coordinate (CSS pixels).
            y: Viewport Y coordinate (CSS pixels).
            text: Text for type, key combo for press, signed pixel delta for scroll.
            target_x: Drag endpoint X (required when action='drag').
            target_y: Drag endpoint Y (required when action='drag').

        Returns:
            Description of the interaction result.

        Raises:
            ValueError: If action is unsupported or coordinates are out of bounds.
        """
        if action not in self._COORD_ACTIONS:
            raise ValueError(f"Invalid coordinate action: {action}. Supported: {sorted(self._COORD_ACTIONS)}")

        vw, vh = await page_viewport_size(self._page)
        if not (0 <= x <= vw and 0 <= y <= vh):
            raise ValueError(
                f"Coordinates ({x}, {y}) out of viewport bounds ({vw}×{vh}). "
                "Use coordinates within the visible viewport area."
            )

        # What the last snapshot saw blocked is stale once the page is acted on.
        self._table.clear_blocked()

        if action == "click":
            if self._humanize.enable_bezier_mouse:
                await bezier_move(self._page, self._mouse_x, self._mouse_y, x, y, self._humanize)
            else:
                await self._page.mouse.move(x, y)
            delay_ms = click_delay(self._humanize)
            await self._page.mouse.down()
            await asyncio.sleep(delay_ms / 1000.0)
            await self._page.mouse.up()
            self._mouse_x, self._mouse_y = x, y
            note = await self._settle_note()
            return f"Clicked at ({x}, {y}){note}"

        if action == "dblclick":
            await self._page.mouse.dblclick(x, y)
            self._mouse_x, self._mouse_y = x, y
            note = await self._settle_note()
            return f"Double-clicked at ({x}, {y}){note}"

        if action == "type":
            if not text:
                raise ValueError("'text' is required for type action")
            if self._humanize.enable_bezier_mouse:
                await bezier_move(self._page, self._mouse_x, self._mouse_y, x, y, self._humanize)
            else:
                await self._page.mouse.move(x, y)
            await self._page.mouse.click(x, y)
            self._mouse_x, self._mouse_y = x, y
            delay_per_char = type_delay(self._humanize)
            await self._page.keyboard.type(text, delay=delay_per_char)
            note = await self._settle_note()
            return f"Typed '{text}' at ({x}, {y}){note}"

        if action == "press":
            if not text:
                raise ValueError("'text' (key combo) is required for press action")
            await self._page.mouse.click(x, y)
            self._mouse_x, self._mouse_y = x, y
            await self._page.keyboard.press(text)
            note = await self._settle_note()
            return f"Pressed '{text}' at ({x}, {y}){note}"

        if action == "hover":
            if self._humanize.enable_bezier_mouse:
                await bezier_move(self._page, self._mouse_x, self._mouse_y, x, y, self._humanize)
            else:
                await self._page.mouse.move(x, y)
            self._mouse_x, self._mouse_y = x, y
            return f"Hovered at ({x}, {y})"

        if action == "scroll":
            if not text:
                raise ValueError("'text' (signed pixel delta) is required for scroll action")
            try:
                delta = int(text)
            except ValueError as exc:
                raise ValueError(f"Scroll requires numeric text (pixel delta), got: {text}") from exc
            await self._page.mouse.move(x, y)
            self._mouse_x, self._mouse_y = x, y
            return await self._scroll_with_report(x, y, delta, f" at ({x}, {y})")

        if action == "drag":
            if target_x is None or target_y is None:
                raise ValueError("'target_x' and 'target_y' are required for drag action")
            if not (0 <= target_x <= vw and 0 <= target_y <= vh):
                raise ValueError(f"Drag target ({target_x}, {target_y}) out of viewport bounds ({vw}×{vh}).")
            if self._humanize.enable_bezier_mouse:
                await bezier_move(self._page, self._mouse_x, self._mouse_y, x, y, self._humanize)
            else:
                await self._page.mouse.move(x, y)
            await self._page.mouse.down()
            if self._humanize.enable_bezier_mouse:
                await bezier_move(self._page, x, y, target_x, target_y, self._humanize)
            else:
                await self._page.mouse.move(target_x, target_y, steps=10)
            await self._page.mouse.up()
            self._mouse_x, self._mouse_y = target_x, target_y
            note = await self._settle_note()
            return f"Dragged from ({x}, {y}) to ({target_x}, {target_y}){note}"

        return f"Unknown coordinate action: {action}"
