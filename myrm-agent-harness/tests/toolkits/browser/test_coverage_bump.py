from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session.ref_metrics import RefNotFoundMetrics
from myrm_agent_harness.toolkits.browser.spa_tracker.loader import (
    get_spa_tracker_script,
)
from myrm_agent_harness.toolkits.browser.wait import WaitStrategy, wait_for_page_ready


def test_interactor_metrics_properties():
    metrics = RefNotFoundMetrics()
    assert metrics.failure_rate == 0.0
    assert metrics.recent_failure_rate == 0.0

    metrics.record_interaction(True, "ref1", "click")
    assert metrics.failure_rate == 1.0
    assert metrics.recent_failure_rate == 1.0
    assert len(metrics.top_failed_refs) == 1
    assert len(metrics.top_failed_actions) == 1

    metrics.to_dict()


def test_spa_tracker_loader():
    script = get_spa_tracker_script()
    assert "window.__myrm_spa_tracker_initialized" in script


@pytest.mark.asyncio
async def test_wait_for_page_ready_spa_stable():
    page = AsyncMock()
    # Mock evaluate to return dict for wait_spa_stable
    page.evaluate.return_value = {"stable": True, "inflightRequests": 0}
    metrics = await wait_for_page_ready(page, strategy=WaitStrategy.SPA_STABLE, max_ms=10)
    assert metrics.strategy == WaitStrategy.SPA_STABLE


def test_spa_tracker_loader_exception(monkeypatch):
    from pathlib import Path

    import myrm_agent_harness.toolkits.browser.spa_tracker.loader as loader

    loader._read_tracker.cache_clear()
    with monkeypatch.context() as unreadable:
        unreadable.setattr(Path, "read_text", MagicMock(side_effect=Exception("mocked error")))
        assert loader.get_spa_tracker_script() == ""

    # A failed read must not be remembered: later browser contexts in the same process still get the tracker.
    assert "window.__myrm_spa_tracker_initialized" in loader.get_spa_tracker_script()
