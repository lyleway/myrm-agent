"""A wait reports only what a probe confirmed: an untracked page, a capped DOM probe or a timed-out network probe is never ready."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.toolkits.browser.wait import WaitStrategy, wait_for_page_ready

_SPA_STABLE: dict[str, object] = {"reason": "spa_stable"}
_UNSUPPORTED: dict[str, object] = {"reason": "unsupported"}
_QUIET: dict[str, object] = {
    "reason": "quiet",
    "elapsed_ms": 500,
    "mutation_count": 3,
    "reset_count": 1,
    "shadow_count": 0,
}
_CAPPED: dict[str, object] = {
    "reason": "capped",
    "elapsed_ms": 600,
    "mutation_count": 9,
    "reset_count": 4,
    "shadow_count": 0,
}


def _page(
    *,
    spa: object = _UNSUPPORTED,
    dom: object = _CAPPED,
    network: BaseException | None = None,
    dom_delay_s: float = 0.0,
) -> MagicMock:
    """A page whose tracker probe answers ``spa``, DOM probe answers ``dom`` and networkidle raises ``network``."""

    async def evaluate(script: str, *args: object, **kwargs: object) -> object:
        if "__myrm_spa_state" in script:
            return spa
        await asyncio.sleep(dom_delay_s)
        return dom

    async def wait_for_load_state(state: str, timeout: float | None = None) -> None:
        if network is not None:
            raise network

    page = MagicMock()
    page.evaluate = AsyncMock(side_effect=evaluate)
    page.wait_for_load_state = AsyncMock(side_effect=wait_for_load_state)
    return page


async def test_spa_probe_reads_the_main_world() -> None:
    page = _page(spa=_SPA_STABLE)

    await wait_for_page_ready(page, strategy=WaitStrategy.SPA_STABLE, max_ms=1000)

    assert page.evaluate.await_args is not None
    assert page.evaluate.await_args.kwargs == {"isolated_context": False}


async def test_spa_stable_page_is_both() -> None:
    page = _page(spa=_SPA_STABLE)

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SPA_STABLE, max_ms=1000)

    assert metrics.reason == "both"


async def test_untracked_page_is_not_confirmed_by_spa() -> None:
    page = _page(spa=_UNSUPPORTED)

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SPA_STABLE, max_ms=1000)

    assert metrics.reason == "capped"


async def test_smart_falls_back_to_network_when_page_is_untracked() -> None:
    page = _page(spa=_UNSUPPORTED, network=None)

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SMART, max_ms=5000)

    assert metrics.reason == "network_only"


async def test_smart_is_both_only_when_spa_confirms() -> None:
    page = _page(spa=_SPA_STABLE)

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SMART, max_ms=5000)

    assert metrics.reason == "both"
    assert metrics.strategy == WaitStrategy.SMART


async def test_smart_untracked_and_unidle_network_is_capped() -> None:
    page = _page(spa=_UNSUPPORTED, dom=_CAPPED, network=TimeoutError("networkidle not reached"))

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SMART, max_ms=600)

    assert metrics.reason == "capped"


async def test_hybrid_capped_dom_probe_is_not_quiet() -> None:
    # The DOM probe hit its cap and the network probe timed out in the same tick: nothing was confirmed.
    page = _page(dom=_CAPPED, network=TimeoutError("networkidle not reached"))

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.HYBRID, max_ms=600)

    assert metrics.reason == "capped"


async def test_hybrid_quiet_without_network_is_quiet() -> None:
    page = _page(dom=_QUIET, network=TimeoutError("networkidle not reached"))

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.HYBRID, max_ms=600)

    assert metrics.reason == "quiet"
    assert metrics.dom_mutation_count == 3


async def test_hybrid_network_without_quiet_is_network_only() -> None:
    page = _page(dom=_CAPPED, network=None)

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.HYBRID, max_ms=600)

    assert metrics.reason == "network_only"


async def test_hybrid_is_both_only_when_both_confirmed() -> None:
    page = _page(dom=_QUIET, network=None)

    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.HYBRID, max_ms=600)

    assert metrics.reason == "both"


async def test_hybrid_cancels_a_probe_that_outlives_the_grace_period() -> None:
    page = _page(dom=_QUIET, network=None, dom_delay_s=5.0)

    started = time.perf_counter()
    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.HYBRID, max_ms=2000, grace_period_ms=50)

    assert metrics.reason == "network_only"
    assert time.perf_counter() - started < 1.0


async def test_smart_fallback_grace_ends_with_the_budget() -> None:
    # SMART gives hybrid the 420 ms left after its 180 ms fast path. The DOM probe is quiet at once and networkidle
    # never comes, so the grace window must run to the end of the 600 ms budget, not to 420 ms less the fast path.
    page = _page(spa=_UNSUPPORTED, dom=_QUIET)

    async def networkidle_never_comes(state: str, timeout: float | None = None) -> None:
        await asyncio.sleep((timeout or 0) / 1000)
        raise TimeoutError("networkidle not reached")

    page.wait_for_load_state = AsyncMock(side_effect=networkidle_never_comes)

    started = time.perf_counter()
    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SMART, max_ms=600, grace_period_ms=5000)

    assert metrics.reason == "quiet"
    assert time.perf_counter() - started >= 0.55
