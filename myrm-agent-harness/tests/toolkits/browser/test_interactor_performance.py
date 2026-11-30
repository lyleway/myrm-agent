"""Performance comparison test for Interactor optimization."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytestmark = pytest.mark.xdist_group("browser_perf")

from myrm_agent_harness.toolkits.browser.session import Interactor
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from tests.toolkits.browser._interactor_factory import make_interactor


@pytest.fixture
def mock_page() -> MagicMock:
    """Create mock Page."""
    page = MagicMock()
    page.evaluate = AsyncMock()
    page.viewport_size = {"width": 1280, "height": 720}
    page.mouse = MagicMock()
    page.mouse.move = AsyncMock()
    page.mouse.wheel = AsyncMock()
    return page


@pytest.fixture
def sample_refs() -> dict[str, RefInfo]:
    """Create sample refs."""
    return {
        "e0": RefInfo(role="button", name="Submit"),
        "e1": RefInfo(role="textbox", name="Email"),
        "e2": RefInfo(role="checkbox", name="Subscribe"),
    }


@pytest.fixture
def interactor(mock_page: MagicMock, sample_refs: dict[str, RefInfo]) -> Interactor:
    """Create Interactor instance."""
    return make_interactor(mock_page, sample_refs)


async def _best_avg_ms(calls_per_round: int, run_round: Callable[[], Awaitable[None]], rounds: int = 3) -> float:
    """Lowest per-call latency over several rounds.

    Contention on a busy machine only ever adds time, so the fastest round is the one that tracks the code.
    """
    best = float("inf")
    for _ in range(rounds):
        start = time.perf_counter()
        await run_round()
        best = min(best, (time.perf_counter() - start) / calls_per_round * 1000)
    return best


@pytest.mark.asyncio
async def test_performance_simple_actions(interactor: Interactor, mock_page: MagicMock) -> None:
    """Test performance of simple actions (click/fill/check)."""
    mock_locator = AsyncMock()
    mock_locator.click = AsyncMock()
    mock_locator.fill = AsyncMock()
    mock_locator.check = AsyncMock()
    mock_locator.get_attribute.return_value = "text"

    with patch.object(mock_page, "locator", return_value=mock_locator):
        # Warm up
        await interactor.interact("click", "e0")

        iterations = 1000

        async def run_round() -> None:
            for _ in range(iterations):
                await interactor.interact("click", "e0")
                await interactor.interact("fill", "e1", "test@example.com")
                await interactor.interact("check", "e2")

        avg_per_call = await _best_avg_ms(iterations * 3, run_round)

        print(f"\n{'=' * 60}")
        print("Performance Test Results:")
        print(f"{'=' * 60}")
        print(f"Calls per round: {iterations * 3:,}")
        print(f"Average per call (best round): {avg_per_call:.4f}ms")
        print(f"Throughput: {1000 / avg_per_call:.0f} calls/sec")
        print(f"{'=' * 60}")

        # Assert performance target (1ms is reasonable for mock operations)
        assert avg_per_call < 1.0, f"Performance regression: {avg_per_call:.4f}ms > 1.0ms"


@pytest.mark.asyncio
async def test_performance_special_actions(interactor: Interactor) -> None:
    """Test performance of special actions (scroll/drag)."""
    mock_locator = AsyncMock()
    mock_locator.bounding_box.return_value = {
        "x": 100,
        "y": 100,
        "width": 200,
        "height": 100,
    }
    mock_locator.drag_to = AsyncMock()
    mock_locator.get_attribute.return_value = "text"

    # Scroll target container that always moves on wheel (moved path, no settle wait).
    state = {"top": 0.0, "height": 100000.0, "client": 720.0}

    async def mock_evaluate(expr: str, arg=None) -> Any:
        if "elementFromPoint" in expr:
            return dict(state)
        return 0

    async def mock_wheel(_dx: int, dy: int) -> None:
        state["top"] = min(state["top"] + dy, max(0.0, state["height"] - state["client"]))

    mock_page = interactor._page
    mock_page.evaluate = AsyncMock(side_effect=mock_evaluate)
    mock_page.mouse.wheel = AsyncMock(side_effect=mock_wheel)

    with patch.object(mock_page, "locator", return_value=mock_locator):
        iterations = 500

        async def run_round() -> None:
            # Every round starts at the top so the container keeps moving instead of hitting the bottom edge.
            state["top"] = 0.0
            for _ in range(iterations):
                await interactor.interact("scroll", "e0", "100")
                await interactor.interact("drag", "e0", "200,150")

        avg_per_call = await _best_avg_ms(iterations * 2, run_round)

        print(f"\n{'=' * 60}")
        print("Special Actions Performance:")
        print(f"{'=' * 60}")
        print(f"Calls per round: {iterations * 2:,}")
        print(f"Average per call (best round): {avg_per_call:.4f}ms")
        print(f"{'=' * 60}")

        assert avg_per_call < 1.0, f"Performance regression: {avg_per_call:.4f}ms > 1.0ms"


@pytest.mark.asyncio
async def test_memory_efficiency(interactor: Interactor) -> None:
    """Test memory efficiency (no function object overhead)."""
    import sys

    # Measure Interactor instance size
    instance_size = sys.getsizeof(interactor)
    refs_size = sys.getsizeof(dict(interactor.refs.items()))

    print(f"\n{'=' * 60}")
    print("Memory Efficiency:")
    print(f"{'=' * 60}")
    print(f"Interactor instance: {instance_size} bytes")
    print(f"Refs dict: {refs_size} bytes")
    print(f"Total: {instance_size + refs_size} bytes")
    print(f"{'=' * 60}")

    # Verify no extra function objects
    assert not hasattr(interactor, "_handle_click")
    assert not hasattr(interactor, "_handle_fill")
    assert not hasattr(interactor, "_execute_action")

    print(" No redundant function objects!")


@pytest.mark.asyncio
async def test_concurrent_interactions(interactor: Interactor, mock_page: MagicMock) -> None:
    """Test concurrent interaction performance."""
    mock_locator = AsyncMock()
    mock_locator.click = AsyncMock()
    mock_locator.fill = AsyncMock()
    mock_locator.check = AsyncMock()
    mock_locator.get_attribute.return_value = "text"

    with patch.object(mock_page, "locator", return_value=mock_locator):
        # Simulate Agent performing 10 concurrent interactions
        start = time.perf_counter()

        tasks = [
            interactor.interact("click", "e0"),
            interactor.interact("fill", "e1", "text1"),
            interactor.interact("check", "e2"),
            interactor.interact("click", "e0"),
            interactor.interact("fill", "e1", "text2"),
            interactor.interact("check", "e2"),
            interactor.interact("click", "e0"),
            interactor.interact("fill", "e1", "text3"),
            interactor.interact("check", "e2"),
            interactor.interact("click", "e0"),
        ]

        results = await asyncio.gather(*tasks)

        elapsed = time.perf_counter() - start

        print(f"\n{'=' * 60}")
        print("Concurrent Interaction Test:")
        print(f"{'=' * 60}")
        print(f"Concurrent tasks: {len(tasks)}")
        print(f"Total time: {elapsed:.4f}s")
        print(f"Average per task: {elapsed / len(tasks) * 1000:.4f}ms")
        print(f"{'=' * 60}")

        assert len(results) == len(tasks)
        assert all("e0" in r or "e1" in r or "e2" in r for r in results)
