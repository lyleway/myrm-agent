"""Browser action capture engine — Playwright CDP event listener.


[INPUT]
- patchright.async_api::Page (POS: Playwright page instance for event attachment)
- capture_bridge::attach_sink, detach_sink, ATTACH_BUDGET_S (POS: the page-scoped binding the capture script reports through)
- types::ActionStep, ActionType, CaptureSession (POS: structured action models)
- utils.bounded_wait::finished_within (POS: waits for the script injection for a budget without cancelling it)
- utils.page_screenshot::capture_page_screenshot (POS: the time-bounded single exit to page screenshots)

[OUTPUT]
- ActionCaptureEngine: start/stop/pause/resume capture on a Playwright Page
- CaptureCallback: Protocol for real-time step notification

[POS]
Core engine that attaches JavaScript event listeners to a Playwright Page: the
listeners are injected into the page's main world through `page.evaluate` on
every navigation, and report back via a `page.expose_function` bridge that
belongs to the page (`capture_bridge`), not to the engine: an engine is made per
recording, a page accepts the binding once. A page that does not take the script
within `INJECT_BUDGET_S` (its main thread is stuck) does not hold `stop` or
`pause`: the injection goes on in the background. Captured DOM events are structured
into ActionStep objects and dispatched to registered callbacks (e.g. SSE,
WebSocket).

Recording quality notes:
- Text input uses a session-based fill model: focus starts a session, each
  keystroke only syncs the value, and the final value is emitted once on
  commit (blur / click-away / change / navigation / pagehide). This avoids
  fragmented `type` steps produced by debounce-based capture, which would be
  re-typed append-style on replay.
- IME composition (Chinese input) is protected: in-progress pinyin is never
  emitted as fragments, and Enter/Escape presses during composition (candidate
  selection/cancellation) are not recorded as page-level actions.
- Unchanged or empty values are dropped (no-op focus, clear-without-commit).
- Enter-press clicks are deduplicated via a keyboard-activation window.
- Multi-select records every selected option value plus its readable label
  (option label, falling back to text/value) so generated skills are both
  lossless and self-describing; single-value selects stay minimal.
- Autocomplete/typeahead option clicks fold into the active fill session.
- Clicks on search/chat chrome that only focus the nearby input fold into the
  fill session (search-style selectors only; form submit buttons unaffected).
- Event targets resolve through open shadow DOM boundaries via `composedPath`
  so selectors point at the real element rather than the shadow host.
- SPA navigations (history.pushState/replaceState, hash changes) are reported
  through the bridge and folded together with real browser navigations.
- Navigation folding lives on the Python side (`_record_navigation`):
  consecutive navigations collapse to the final hop, and a navigation that
  immediately follows an action step is merged into that step's URL instead of
  emitting a redundant NAVIGATE step.

This module is agent-agnostic — it operates on a raw Playwright Page and has
zero imports from `agent/`, `runtime/`, or `backends/`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
import uuid
from dataclasses import replace
from importlib.resources import files
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from ..utils.bounded_wait import finished_within
from ..utils.page_screenshot import ATTACHED_BUDGET_S, capture_page_screenshot
from .capture_bridge import ATTACH_BUDGET_S, attach_sink, detach_sink
from .types import ActionStep, ActionType, CaptureSession

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

# A navigation arriving within this window after an action step (click/dblclick/press)
# is considered caused by that action and folded into its URL instead of producing
# a standalone NAVIGATE step.
_NAV_ACTION_WINDOW_S = 1.5

# A healthy page takes the capture script in milliseconds. One that does not answer within this budget (its main
# thread is stuck in a script) keeps the injection running and is left as it is, so that ``stop`` and ``pause`` are not
# held by it; the script is installed when the page answers.
INJECT_BUDGET_S = 5.0

_CAPTURE_JS = files(__package__).joinpath("capture_script.js").read_text(encoding="utf-8")


@runtime_checkable
class CaptureCallback(Protocol):
    """Protocol for receiving captured action steps in real-time."""

    async def on_step(self, step: ActionStep) -> None: ...


class ActionCaptureEngine:
    """Playwright-based browser action capture engine.

    Attaches JS event listeners to a Page and bridges DOM events back to Python
    via `page.expose_function`. Thread-safe for concurrent SSE consumers.
    """

    def __init__(self, page: Page, *, capture_screenshots: bool = True) -> None:
        self._page = page
        self._capture_screenshots = capture_screenshots
        self._session: CaptureSession | None = None
        self._callbacks: list[CaptureCallback] = []
        # Whether `_on_navigation` is registered on the page: from `start` until `stop`, so engines that follow one
        # another on a page do not pile their listeners up there.
        self._listening = False
        self._lock = asyncio.Lock()

    @property
    def session(self) -> CaptureSession | None:
        return self._session

    def add_callback(self, cb: CaptureCallback) -> None:
        self._callbacks.append(cb)

    def remove_callback(self, cb: CaptureCallback) -> None:
        with contextlib.suppress(ValueError):
            self._callbacks.remove(cb)

    async def start(self, start_url: str = "") -> CaptureSession:
        """Start a new capture session on the attached page.

        Raises:
            CaptureAttachTimeoutError: The page did not answer the registration of the capture binding within
                ``ATTACH_BUDGET_S``. The engine is left as it was, and the lock is free again, so ``stop`` and a
                later ``start`` are not held up; that start waits for the same registration.
        """
        async with self._lock:
            # Everything that can wait on the page comes first: a start that fails leaves no session behind.
            await attach_sink(self._page, self._on_action_event, budget_s=ATTACH_BUDGET_S)
            if not self._listening:
                self._page.on("framenavigated", self._on_navigation)
                self._listening = True

            session_id = uuid.uuid4().hex[:12]
            self._session = CaptureSession(
                session_id=session_id,
                start_url=start_url or self._page.url,
            )
            await self._inject_capture(active=True)

            logger.info(f"Action capture started: session={session_id}")
            return self._session

    async def stop(self) -> CaptureSession | None:
        """Stop capture and return the completed session."""
        async with self._lock:
            if not self._session:
                return None
            self._session.status = "stopped"
            await self._inject_capture(active=False)
            self._detach()
            session = self._session
            logger.info(f"Action capture stopped: session={session.session_id}, steps={len(session.steps)}")
            return session

    def _detach(self) -> None:
        """Leave the page: the binding stays on it for the engines that follow, nothing is routed here any more."""
        detach_sink(self._page, self._on_action_event)
        if self._listening:
            self._page.remove_listener("framenavigated", self._on_navigation)
            self._listening = False

    async def pause(self) -> None:
        """Pause capture (events are silently dropped on the JS side)."""
        if self._session and self._session.status == "recording":
            self._session.status = "paused"
            await self._inject_capture(active=False)

    async def resume(self) -> None:
        """Resume paused capture."""
        if self._session and self._session.status == "paused":
            self._session.status = "recording"
            await self._inject_capture(active=True)

    async def _inject_capture(self, *, active: bool) -> None:
        """(Re)inject capture listeners and sync the active gate in the main world.

        The ``expose_function`` bridge only reaches Python from the main world;
        patchright's default isolated world sees a stub that silently drops calls.
        `add_init_script` is deliberately not used: a main-world context is only
        materialized lazily after navigation, so listeners would silently stop
        firing. Injecting via `evaluate` on every navigation keeps the listeners
        and the state gate in one world, so stop/pause/resume always control
        exactly the listeners that produce steps. Re-injection is idempotent:
        `capture_script.js` guards on `window.__myrmActionCapture`.

        The wait is bounded and never cancels the injection (``utils.bounded_wait``): a page that does not answer
        within ``INJECT_BUDGET_S`` finishes it later, in the order the calls were made, so the last gate set wins.
        """
        injection = asyncio.ensure_future(self._evaluate_capture(active=active))
        if not await finished_within([injection], INJECT_BUDGET_S):
            logger.warning(
                "The page did not take the capture script within %g s; it goes on in the background", INJECT_BUDGET_S
            )

    async def _evaluate_capture(self, *, active: bool) -> None:
        try:
            await self._page.evaluate(_CAPTURE_JS, isolated_context=False)
            await self._page.evaluate(
                f"window.__myrmCaptureActive = {'true' if active else 'false'}", isolated_context=False
            )
        except Exception:
            logger.debug("Capture injection failed (page may have closed)")

    async def _on_action_event(self, raw_json: str) -> None:
        """Bridge callback invoked from JS — parse and dispatch."""
        if not self._session or self._session.status != "recording":
            return

        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON from capture bridge")
            return

        action_str = data.get("action", "")
        try:
            action_type = ActionType(action_str)
        except ValueError:
            logger.debug(f"Unknown action type: {action_str}")
            return

        # SPA navigations reported from JS are folded here together with real
        # navigations (same collapsing rules, no screenshot, no step push).
        if action_type == ActionType.NAVIGATE:
            await self._record_navigation(data.get("url", ""))
            return

        screenshot_b64: str | None = None
        if self._capture_screenshots and action_type != ActionType.HOVER:
            try:
                # Shown only to the person recording, who sees the page as it is, so nothing is masked.
                raw = await capture_page_screenshot(self._page, budget_s=ATTACHED_BUDGET_S, mask_passwords=False)
                screenshot_b64 = base64.b64encode(raw).decode("ascii")
            except Exception:
                pass

        step = ActionStep(
            seq=self._session.next_seq,
            action=action_type,
            selector=data.get("selector", ""),
            value=data.get("value", ""),
            url=data.get("url", ""),
            title=data.get("title", ""),
            timestamp=data.get("ts", 0.0),
            screenshot_b64=screenshot_b64,
            element_text=data.get("elementText", ""),
            element_role=data.get("elementRole", ""),
            is_password=data.get("isPassword", False),
            modifiers=data.get("modifiers", []),
            label=data.get("label", ""),
        )

        self._session.add_step(step)

        for cb in self._callbacks:
            try:
                await cb.on_step(step)
            except Exception:
                logger.exception("Capture callback error")

    async def _on_navigation(self, frame: object) -> None:
        """Handle frame navigation events during recording."""
        if not self._session or self._session.status != "recording":
            return
        try:
            page_frame = self._page.main_frame
            if hasattr(frame, "url") and frame == page_frame:
                # The previous document's JS context (and its listeners) was
                # destroyed by navigation, so listeners must be re-injected
                # before the next interaction can be recorded.
                await self._inject_capture(active=True)
                await self._record_navigation(getattr(frame, "url", ""))
        except Exception:
            logger.debug("Navigation capture failed (page may have closed)")

    async def _record_navigation(self, url: str) -> None:
        """Record a NAVIGATE step, folding redundant hops.

        Two folding rules:
        1. A navigation arriving within `_NAV_ACTION_WINDOW_S` after a click /
           dblclick / press step is caused by that action — the step's URL is
           updated to the destination and no standalone NAVIGATE is emitted.
        2. Consecutive NAVIGATE steps collapse to the last hop (redirect chains).
        """
        session = self._session
        assert session is not None  # both callers return unless a session is recording
        steps = session.steps

        if steps:
            last = steps[-1]
            now = time.time()
            action_follow = last.action in {
                ActionType.CLICK,
                ActionType.DBLCLICK,
                ActionType.PRESS,
            }
            if action_follow and (now - last.timestamp) < _NAV_ACTION_WINDOW_S:
                steps[-1] = replace(last, url=url)
                return

            if last.action == ActionType.NAVIGATE:
                steps[-1] = replace(last, value=url, url=url)
                return

        session.add_step(
            ActionStep(
                seq=session.next_seq,
                action=ActionType.NAVIGATE,
                selector="",
                value=url,
                url=url,
                title="",
            )
        )
