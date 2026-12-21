"""Element interaction — single responsibility.

[INPUT]
- patchright.async_api::Page (POS: Patchright page instance)
- snapshot::RefInfo, restore_page_refs (POS: element ref metadata; lets the browser resolve the refs of the whole page again)
- exceptions::RefNotFoundError, RefBlockedError, AriaAcquisitionError (POS: structured ref-not-found exception; the ref names an element an open layer covers; the page could not produce a snapshot)
- pool.humanize_config::HumanizeConfig (POS: humanization parameters of the interaction layer)
- session.ref_table::RefTable (POS: refs accumulated per document)
- session.interactor_click_mixin::ClickInteractMixin (POS: Bézier-mouse click trajectory + reachability guard)
- session.interactor_scroll_mixin::ScrollHumanizeMixin (POS: humanized wheel-input scrolling behaviors)
- session.interactor_scroll_targeting_mixin::ScrollTargetingMixin (POS: CAREFUL pre-interaction target centering)
- session.interactor_coord_mixin::CoordInteractMixin (POS: coordinate-based Visual Mode interactions)
- session.interactor_ref_action_mixin::RefActionMixin (POS: ref verb dispatch on a resolved locator)
- session.ref_metrics::RefNotFoundMetrics, RefDiagnosticsMixin (POS: ref failure statistics + diagnosis behaviors)
- wait::settle_after_action, capped_note (POS: the wait an interaction ends with: the requests the action started, within a cap; the note for a wait that hit it)

[OUTPUT]
- Interactor: element interaction manager (supports humanized delays + Bézier mouse via HumanizeConfig)

[POS]
Element interaction manager. Responsibilities:
1. Ref-based operations (15 actions: click/dblclick/type/fill/fill_credential/press/hover/focus/select/scroll/scroll_to_bottom/upload_file/drag/check/uncheck)
2. Ref resolution: a ref is the browser's own handle (`aria-ref=e16`), so it reaches the element the snapshot
   listed or fails; it is never rebuilt from a role and a name. The browser resolves a ref against its latest
   snapshot only, so a ref of the top frame that a snapshot of just a region or an open layer left out is first
   brought back by one whole-page capture
3. Interaction timeout control (10s)
4. Ref failure diagnosis (URL change detection + smart suggestion generation + context refs sampling)
5. Failure monitoring (failure rate, hot refs, hot actions statistics + periodic log output)

Ref interaction orchestration lives here (action validation, the covered-by-a-layer and gone-element answers,
the wait after the action in the element's own document with a note on the answer when it hit its cap, the answers
to a failed interaction); `require_ref_present` raises the two refusals without acting, so a caller can refuse
before it asks a person to approve an action that cannot run. The verbs themselves, humanized scrolling
(wheel-burst delivery, honest reporting, scroll_to_bottom progress loop), CAREFUL pre-interaction target centering,
Bézier-mouse click trajectory,
coordinate interactions (interact_at), and ref-failure diagnosis are provided by RefActionMixin,
ScrollHumanizeMixin, ScrollTargetingMixin, ClickInteractMixin, CoordInteractMixin, and RefDiagnosticsMixin
respectively. Single responsibility: only handles element interaction logic; does not handle navigation,
snapshot, extraction, etc. Tab-level URL state is managed by TabController.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.redact import redact_sensitive_text
from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError, RefBlockedError, RefNotFoundError
from myrm_agent_harness.toolkits.browser.pool.humanize_config import HumanizeConfig
from myrm_agent_harness.toolkits.browser.session.interactor_click_mixin import (
    ClickInteractMixin,
)
from myrm_agent_harness.toolkits.browser.session.interactor_coord_mixin import (
    CoordInteractMixin,
)
from myrm_agent_harness.toolkits.browser.session.interactor_ref_action_mixin import (
    RefActionMixin,
)
from myrm_agent_harness.toolkits.browser.session.interactor_scroll_mixin import (
    ScrollHumanizeMixin,
)
from myrm_agent_harness.toolkits.browser.session.interactor_scroll_targeting_mixin import (
    ScrollTargetingMixin,
)
from myrm_agent_harness.toolkits.browser.session.ref_metrics import (
    RefDiagnosticsMixin,
    RefNotFoundMetrics,
)
from myrm_agent_harness.toolkits.browser.session.ref_table import RefTable
from myrm_agent_harness.toolkits.browser.snapshot import restore_page_refs
from myrm_agent_harness.toolkits.browser.wait import capped_note, settle_after_action

if TYPE_CHECKING:
    from patchright.async_api import Frame, Locator, Page

logger = logging.getLogger(__name__)
_VALID_ACTIONS = frozenset(
    {
        "click",
        "dblclick",
        "type",
        "fill",
        "press",
        "hover",
        "focus",
        "select",
        "scroll",
        "scroll_to_bottom",
        "upload_file",
        "drag",
        "check",
        "uncheck",
        "fill_credential",
    }
)
# Only the actions that move the pointer, the focus or the viewport start no request the next read depends on;
# every other action ends by waiting for the requests it started.
_NO_SETTLE_ACTIONS = frozenset({"hover", "focus", "scroll", "scroll_to_bottom"})
# An element a snapshot listed is in the document within this; later it is gone, and its ref names nothing.
_ATTACH_TIMEOUT_MS = 800


def _is_target_closed(error_msg: str) -> bool:
    return "TargetClosedError" in error_msg or "Target closed" in error_msg or "has been closed" in error_msg


class Interactor(
    ScrollHumanizeMixin,
    ScrollTargetingMixin,
    CoordInteractMixin,
    ClickInteractMixin,
    RefDiagnosticsMixin,
    RefActionMixin,
):
    """Element interaction manager — single responsibility.

    Responsibilities:
    1. Ref-based actions (15 types: click/dblclick/type/fill/fill_credential/press/hover/focus/select/scroll/scroll_to_bottom/upload_file/drag/check/uncheck)
    2. Ref resolution (ref -> `aria-ref` Locator, frames and shadow roots included)
    3. Interaction timeout control (10 s)
    4. Ref-not-found diagnosis (URL change detection + smart suggestion generation + context ref sampling)
    5. Failure monitoring (failure rate, hot refs/actions statistics + periodic log output)

    The verbs (`_perform_ref_action`), scrolling (wheel-burst inertial delivery,
    honest reporting, CAREFUL pre-interaction target centering), Bézier-mouse
    click trajectory, coordinate interactions (interact_at), and ref-failure
    diagnosis (`_get_context_refs`/`_log_metrics_if_needed`) are inherited from
    RefActionMixin, ScrollHumanizeMixin, ScrollTargetingMixin, CoordInteractMixin,
    ClickInteractMixin, and RefDiagnosticsMixin.

    Not responsible for: navigation, snapshot generation, content extraction, etc.
    """

    def __init__(
        self,
        page: Page,
        last_snapshot_url: str | None = None,
        humanize: HumanizeConfig | None = None,
    ):
        """Initialize Interactor

        Args:
            page: Patchright Page Instance
            last_snapshot_url: URL of the tab's last snapshot (used for smart diagnosis on ref failure).
            humanize: Interaction humanization config. None defaults to FAST (no humanization).
        """
        self._page = page
        self._table = RefTable(last_snapshot_url)
        self._metrics = RefNotFoundMetrics()
        self._humanize = humanize or HumanizeConfig()
        self._mouse_x: float = 0.0
        self._mouse_y: float = 0.0

    @property
    def refs(self) -> RefTable:
        """The refs the snapshots of this tab handed out."""
        return self._table

    def _ref_not_found(self, ref: str, action: str, text: str) -> RefNotFoundError:
        """Record a failed ref lookup and build the structured error the agent recovers from."""
        self._metrics.record_interaction(failed=True, ref=ref, action=action)
        current_url = self._page.url
        logger.warning(
            "Ref not found: %s (action=%s, page=%s). Total refs: %d, Failure rate: %.1f%% (recent: %.1f%%)",
            ref,
            action,
            redact_sensitive_text(current_url)[:80],
            len(self._table),
            self._metrics.failure_rate * 100,
            self._metrics.recent_failure_rate * 100,
        )
        self._log_metrics_if_needed()
        return RefNotFoundError(
            ref=ref,
            total_refs=len(self._table),
            ref_range=self._table.ref_range(),
            context_refs=self._get_context_refs(max_total=15),
            last_snapshot_url=self._table.last_snapshot_url,
            context={"action": action, "text": text if text else None, "page_url": current_url},
        )

    async def _require_attached(self, locator: Locator, ref: str, action: str, text: str) -> None:
        """Fail loudly when the element the ref named is no longer in the document.

        A ref is the browser's handle on one element: an element the page removed or replaced leaves its ref naming
        nothing, and the locator then times out. That is reported as a missing ref, never answered by another element.
        """
        try:
            await locator.wait_for(state="attached", timeout=_ATTACH_TIMEOUT_MS)
        except Exception as exc:
            if _is_target_closed(str(exc)):
                raise
            raise self._ref_not_found(ref, action, text) from exc

    def _resolve(self, ref: str, action: str, text: str) -> Locator:
        """The locator of a ref the snapshots listed; a ref they never listed or showed covered by a layer is refused."""
        if (blocked := self._table.blocked(ref)) is not None:
            raise RefBlockedError(ref, blocked.role, blocked.name)
        if ref not in self._table:
            raise self._ref_not_found(ref, action, text)
        return self._page.locator(f"aria-ref={ref}")

    async def _attach(self, locator: Locator, ref: str, action: str, text: str) -> None:
        """Make the ref resolvable again when a region snapshot left it out, then require its element to exist."""
        if self._table.needs_page_snapshot(ref):
            await self._restore_page_refs()
        await self._require_attached(locator, ref, action, text)

    async def require_ref_present(self, ref: str, action: str, text: str = "") -> None:
        """Raise what `interact` would raise for a ref whose element is gone or covered, without acting on it.

        Lets a caller refuse before it asks a person to approve an action that cannot run. A tab that closed
        meanwhile is not judged here: the interaction that follows meets it and answers it.
        """
        try:
            await self._attach(self._resolve(ref, action, text), ref, action, text)
        except (RefNotFoundError, RefBlockedError):
            raise
        except Exception:
            logger.debug(
                "Ref presence check for %s ended in an error the interaction itself reports", ref, exc_info=True
            )

    async def _restore_page_refs(self) -> None:
        """Let the browser resolve the refs of earlier snapshots again.

        The browser looks a ref up in its latest snapshot only, so a snapshot of a region or of a page with an open
        layer leaves the other refs of the document unresolvable although their elements are untouched. One
        whole-page capture brings back the elements that kept their role and name; the ones the page removed or
        renamed stay unresolvable, which the attach check right after reports.
        """
        try:
            await restore_page_refs(self._page)
        except AriaAcquisitionError:
            return
        self._table.page_captured()

    async def _owner_frame(self, locator: Locator) -> Page | Frame:
        """The frame the element lives in: the wait after an action watches the requests of that document."""
        try:
            handle = await locator.element_handle(timeout=_ATTACH_TIMEOUT_MS)
            try:
                return await handle.owner_frame() or self._page
            finally:
                await handle.dispose()
        except Exception:
            return self._page

    async def _assert_not_password_field(self, locator: Locator, verb: str) -> None:
        """Refuse plain-text input into a password field.

        A ref locator may resolve to a password input; typing or filling plain
        text there would leak the secret into snapshots and logs. Agents must
        use the dedicated ``fill_credential`` action instead. ``verb`` reads
        naturally in the raised error ("typing" / "filling").
        """
        try:
            input_type = await locator.get_attribute("type", timeout=1000)
        except Exception:
            return
        if input_type and input_type.lower() == "password":
            raise ValueError(
                "SecurityError: Plain text "
                f"{verb} into a password field is strictly forbidden. "
                "You MUST use the 'fill_credential' action and provide the "
                "credential label instead of the plain text password."
            )

    async def interact(self, action: str, ref: str, text: str = "") -> str:
        """Execute an element interaction.

        Args:
            action: Interaction action (click/type/fill/...).
            ref: Element ref from a snapshot, used as written (e16, f2e5, ...).
            text: Interaction text (required for type/fill/press/select).

        Returns:
            Description of the interaction result.

        Raises:
            ValueError: If the action is invalid.
            RefBlockedError: If an open dialog or overlay covers the element.
            RefNotFoundError: If the ref names no element now (never listed, or the page removed or replaced it).
        """
        if action not in _VALID_ACTIONS:
            raise ValueError(f"Invalid action: {action}, must be one of {_VALID_ACTIONS}")

        locator = self._resolve(ref, action, text)
        try:
            await self._attach(locator, ref, action, text)
            settle_target = self._page if action in _NO_SETTLE_ACTIONS else await self._owner_frame(locator)

            # CAREFUL-only: bring the target into the viewport center band with the same
            # humanized wheel stack used by explicit scrolls, instead of Playwright's
            # implicit one-shot scrollIntoViewIfNeeded (instant JS jump, CDP fingerprint).
            # Scroll actions own their own positioning, so they are excluded.
            if self._humanize.enable_bezier_mouse and action not in ("scroll", "scroll_to_bottom"):
                await self._ensure_target_in_view(locator)

            # What the last snapshot saw blocked is stale once the page is acted on.
            self._table.clear_blocked()
            result = await self._perform_ref_action(action, ref, text, locator)
            if action not in _NO_SETTLE_ACTIONS:
                result += capped_note(await settle_after_action(settle_target))
            self._metrics.record_interaction(failed=False)
            return result
        except RefNotFoundError:
            raise
        except Exception as e:
            error_msg = str(e)
            target_closed = _is_target_closed(error_msg)
            if target_closed:
                # A tab the user closed or that detached is a state the agent can act on, so it is answered, not raised.
                try:
                    is_closed = self._page.is_closed()
                except Exception:
                    is_closed = True
                if is_closed:
                    logger.warning(f"Browser interaction target closed: {error_msg}")
                    return (
                        f"Interaction failed: The browser tab was closed or detached ({error_msg}). "
                        "The target page is no longer available. Please inspect open tabs or ask the user."
                    )
            if target_closed or "Timeout" in error_msg:
                logger.warning("Browser interaction failed: %s", error_msg)
            raise
