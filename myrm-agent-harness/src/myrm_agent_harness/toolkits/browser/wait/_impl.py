"""Wait strategy implementations — internal module.


[INPUT]
- _types::WaitStrategy, WaitMetrics, ReasonType (POS: type definitions)
- _dom_stable_js::generate_dom_stable_js (POS: JS generator)
- patchright.async_api::Page (POS: Patchright page instance)

[OUTPUT]
- is_navigation_interrupt: whether an exception means a navigation replaced the probed document
- wait_networkidle_only: network idle detection only
- wait_dom_stable_only: DOM stability detection only
- wait_spa_stable: SPA stability, read from the page's main world
- wait_smart: adaptive detection
- wait_hybrid: hybrid detection

[POS]
Concrete wait strategy implementations. Each strategy function receives a Page instance and parameters, returns WaitMetrics.
Dispatched by wait_for_page_ready in wait/__init__.py.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from functools import cache
from typing import TYPE_CHECKING

from ._dom_stable_js import generate_dom_stable_js
from ._types import ReasonType, WaitMetrics, WaitStrategy

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)


@cache
def _timeout_errors() -> tuple[type[BaseException], ...]:
    """Builtin plus patchright timeout types.

    Patchright raises its own TimeoutError (a subclass of Error, NOT builtins.TimeoutError), so both
    must be caught wherever a wait may time out. Resolved on first failure so importing this module
    never loads patchright.
    """
    try:
        from patchright.async_api import TimeoutError as PlaywrightTimeoutError
    except ImportError:
        return (TimeoutError,)
    return (TimeoutError, PlaywrightTimeoutError)


@cache
def _probe_errors() -> tuple[type[BaseException], ...]:
    """What a probe can fail with on a page that is still usable: a timeout, a driver error or an OS error."""
    return (*_timeout_errors(), RuntimeError, OSError)


_NAVIGATION_INTERRUPT_TEXT = "Execution context was destroyed"


@cache
def _driver_error_type() -> type[BaseException] | None:
    """Patchright's base error, resolved on first use so importing this module never loads patchright."""
    try:
        from patchright.async_api import Error
    except ImportError:
        return None
    return Error


def is_navigation_interrupt(exc: BaseException) -> bool:
    """True when a navigation replaced the document a probe was evaluating in.

    Patchright reports it as a bare ``Error`` with no subclass, so the driver's message is the only signal.
    Other driver errors (a closed page, a lost browser) are not interruptions: no wait can continue after them.
    """
    error_type = _driver_error_type()
    return error_type is not None and isinstance(exc, error_type) and _NAVIGATION_INTERRUPT_TEXT in str(exc)


def _elapsed_ms_since(start_time: float) -> int:
    """Return milliseconds elapsed since start_time (perf_counter based)."""
    return int((time.perf_counter() - start_time) * 1000)


# The tracker is installed in the main world, and an evaluate defaults to an isolated world that cannot see it.
_SPA_STABLE_JS = """() => new Promise((resolve) => {
    if (!window.__myrm_spa_state) {
        resolve({ reason: "unsupported" });
        return;
    }
    if (window.__myrm_spa_state.stable) {
        resolve({ reason: "spa_stable" });
        return;
    }
    window.__myrm_spa_stable_resolve = () => resolve({ reason: "spa_stable" });
})"""


async def wait_networkidle_only(page: Page, max_ms: int, start_time: float) -> WaitMetrics:
    """Network idle detection only."""
    try:
        await page.wait_for_load_state("networkidle", timeout=max_ms)
        elapsed_ms = _elapsed_ms_since(start_time)
        logger.debug(f"Wait: networkidle after {elapsed_ms}ms")
        return WaitMetrics(
            strategy=WaitStrategy.NETWORKIDLE,
            reason="network_only",
            elapsed_ms=elapsed_ms,
            network_idle_ms=elapsed_ms,
        )
    except _probe_errors():
        elapsed_ms = _elapsed_ms_since(start_time)
        logger.debug(f"Wait: networkidle timeout or error after {elapsed_ms}ms")
        return WaitMetrics(
            strategy=WaitStrategy.NETWORKIDLE,
            reason="capped",
            elapsed_ms=elapsed_ms,
        )


async def wait_dom_stable_only(page: Page, max_ms: int, quiet_ms: int, start_time: float) -> WaitMetrics:
    """DOM stability detection only."""
    try:
        result = await page.evaluate(generate_dom_stable_js(max_ms, quiet_ms))
    except _probe_errors():
        elapsed_ms = _elapsed_ms_since(start_time)
        logger.debug(f"Wait: DOM stable evaluate error after {elapsed_ms}ms")
        return WaitMetrics(strategy=WaitStrategy.DOM_STABLE, reason="capped", elapsed_ms=elapsed_ms)

    elapsed_ms = _elapsed_ms_since(start_time)

    if isinstance(result, dict):
        reason_map: dict[str, ReasonType] = {
            "quiet": "quiet",
            "capped": "capped",
            "nobody": "capped",
        }
        reason = reason_map.get(result.get("reason", "capped"), "capped")

        return WaitMetrics(
            strategy=WaitStrategy.DOM_STABLE,
            reason=reason,
            elapsed_ms=elapsed_ms,
            dom_stable_ms=result.get("elapsed_ms", elapsed_ms),
            dom_mutation_count=result.get("mutation_count", 0),
            dom_reset_count=result.get("reset_count", 0),
            shadow_dom_count=result.get("shadow_count", 0),
        )
    return WaitMetrics(strategy=WaitStrategy.DOM_STABLE, reason="capped", elapsed_ms=elapsed_ms)


async def wait_spa_stable(page: Page, max_ms: int, start_time: float) -> WaitMetrics:
    """SPA stability: the tracker reports no tracked request and no DOM or route change for a while.

    Only ``spa_stable`` is a confirmation. A page without the tracker, or one that does not settle in time, is
    ``capped``: nothing was confirmed, so the caller must not report the page ready.
    """
    try:
        # page.evaluate() has no timeout kwarg; bound it via asyncio.wait_for so a
        # never-resolving SPA promise is capped at max_ms instead of hanging forever.
        result = await asyncio.wait_for(
            page.evaluate(_SPA_STABLE_JS, isolated_context=False),
            timeout=max_ms / 1000,
        )
    except _probe_errors():
        elapsed_ms = _elapsed_ms_since(start_time)
        logger.debug(f"Wait: SPA stable timeout or error after {elapsed_ms}ms")
        return WaitMetrics(strategy=WaitStrategy.SPA_STABLE, reason="capped", elapsed_ms=elapsed_ms)

    elapsed_ms = _elapsed_ms_since(start_time)
    if isinstance(result, dict) and result.get("reason") == "spa_stable":
        logger.debug(f"Wait: SPA stable after {elapsed_ms}ms")
        return WaitMetrics(
            strategy=WaitStrategy.SPA_STABLE,
            reason="both",
            elapsed_ms=elapsed_ms,
            dom_stable_ms=elapsed_ms,
            network_idle_ms=elapsed_ms,
        )
    logger.debug(f"Wait: SPA stable not confirmed after {elapsed_ms}ms: {result}")
    return WaitMetrics(strategy=WaitStrategy.SPA_STABLE, reason="capped", elapsed_ms=elapsed_ms)


async def wait_smart(
    page: Page,
    max_ms: int,
    quiet_ms: int,
    grace_period_ms: int,
    start_time: float,
) -> WaitMetrics:
    """Adaptive detection (fast path first, accuracy guaranteed).

    Strategy:
    1. Fast path: SPA stable, then networkidle; each probe waits at most min(max_ms × 0.3, 500ms)
    2. Only a confirmed SPA-stable page is ``both`` from the fast path; a networkidle answer alone is ``network_only``
    3. A probe that cannot judge (no tracker, timeout) hands the decision to the next step
    4. Nothing confirmed in the fast path → hybrid with the remaining budget; its answer is returned as it is, so
       ``both``, ``quiet``, ``network_only`` or ``capped`` all reach the caller with the reason that was confirmed
    """
    fast_timeout_ms = min(int(max_ms * 0.3), 500)

    spa = await wait_spa_stable(page, fast_timeout_ms, start_time)
    if spa.reason == "both":
        elapsed_ms = _elapsed_ms_since(start_time)
        logger.debug(f"Wait: SMART strategy - SPA stable confirmed in {elapsed_ms}ms")
        return WaitMetrics(
            strategy=WaitStrategy.SMART,
            reason="both",
            elapsed_ms=elapsed_ms,
            network_idle_ms=elapsed_ms,
            dom_stable_ms=elapsed_ms,
        )

    try:
        await page.wait_for_load_state("networkidle", timeout=fast_timeout_ms)
    except _timeout_errors():
        elapsed_fast = _elapsed_ms_since(start_time)
        remaining_ms = max(0, max_ms - elapsed_fast)

        if remaining_ms < 100:
            return WaitMetrics(
                strategy=WaitStrategy.SMART,
                reason="capped",
                elapsed_ms=elapsed_fast,
            )

        logger.debug(
            f"Wait: SMART strategy - networkidle timeout after {elapsed_fast}ms, "
            f"switching to hybrid (remaining={remaining_ms}ms)"
        )
        hybrid_metrics = await wait_hybrid(page, remaining_ms, quiet_ms, grace_period_ms, start_time)
        return replace(hybrid_metrics, strategy=WaitStrategy.SMART)

    elapsed_ms = _elapsed_ms_since(start_time)
    logger.debug(f"Wait: SMART strategy - networkidle confirmed in {elapsed_ms}ms")
    return WaitMetrics(
        strategy=WaitStrategy.SMART,
        reason="network_only",
        elapsed_ms=elapsed_ms,
        network_idle_ms=elapsed_ms,
    )


async def _cancel_and_settle[T, U](first: asyncio.Task[T], second: asyncio.Task[U]) -> None:
    """Cancel both hybrid probes and wait until neither outlives the call.

    Not suppressing CancelledError here: gather with return_exceptions reports the probes' own cancellations
    as values, so a CancelledError that reaches this point belongs to the caller and must keep propagating.
    """
    first.cancel()
    second.cancel()
    await asyncio.gather(first, second, return_exceptions=True)


def _succeeded[T](task: asyncio.Task[T]) -> bool:
    """Whether a probe finished without failing; a timeout or a driver error means it confirmed nothing.

    A navigation that destroyed the probed document and any other unexpected error are raised, so the
    caller can re-arm the wait or surface the failure.
    """
    if not task.done() or task.cancelled():
        return False
    error = task.exception()
    if error is None:
        return True
    if is_navigation_interrupt(error):
        raise error
    if isinstance(error, _timeout_errors()):
        logger.debug(f"Wait: hybrid probe timed out: {error}")
        return False
    if isinstance(error, RuntimeError | OSError):
        logger.warning(f"Wait: hybrid probe failed: {error}")
        return False
    raise error


def _hybrid_reason(dom_quiet: bool, network_idle: bool) -> ReasonType:
    if dom_quiet and network_idle:
        return "both"
    if dom_quiet:
        return "quiet"
    if network_idle:
        return "network_only"
    return "capped"


def _count(report: dict[str, object] | None, key: str) -> int:
    """A counter the DOM probe reported; 0 when the probe reported none or reported it as something other than a number."""
    value = report.get(key) if report is not None else None
    return int(value) if isinstance(value, int | float) else 0


async def wait_hybrid(page: Page, max_ms: int, quiet_ms: int, grace_period_ms: int, start_time: float) -> WaitMetrics:
    """Hybrid detection: DOM stability and network idle, each counted only when it confirmed the page.

    Strategy:
    1. Run the DOM probe and the network probe in parallel, both bounded by max_ms from now
    2. When the first one finishes, the other gets grace_period_ms, never past that same max_ms
    3. A probe counts when it finished without failing; the DOM probe counts only when it saw quiet
    """
    probes_started = time.perf_counter()
    dom_task = asyncio.create_task(page.evaluate(generate_dom_stable_js(max_ms, quiet_ms)))
    network_task = asyncio.create_task(page.wait_for_load_state("networkidle", timeout=max_ms))
    try:
        done, pending = await asyncio.wait({dom_task, network_task}, return_when=asyncio.FIRST_COMPLETED)
        first_ms = _elapsed_ms_since(start_time)
        last_ms = first_ms
        if pending:
            # The probes' own timers started at probes_started; start_time may be older (SMART's fallback).
            budget_left_ms = max(0, max_ms - _elapsed_ms_since(probes_started))
            await asyncio.wait(pending, timeout=min(grace_period_ms, budget_left_ms) / 1000)
            last_ms = _elapsed_ms_since(start_time)
    finally:
        await _cancel_and_settle(dom_task, network_task)

    dom_ok = _succeeded(dom_task)
    network_ok = _succeeded(network_task)
    dom_result = dom_task.result() if dom_ok else None
    counts = dom_result if isinstance(dom_result, dict) else None
    dom_quiet = counts is not None and counts.get("reason") == "quiet"
    return WaitMetrics(
        strategy=WaitStrategy.HYBRID,
        reason=_hybrid_reason(dom_quiet, network_ok),
        elapsed_ms=_elapsed_ms_since(start_time),
        network_idle_ms=(first_ms if network_task in done else last_ms) if network_ok else None,
        dom_stable_ms=(first_ms if dom_task in done else last_ms) if dom_quiet else None,
        dom_mutation_count=_count(counts, "mutation_count"),
        dom_reset_count=_count(counts, "reset_count"),
        shadow_dom_count=_count(counts, "shadow_count"),
    )
