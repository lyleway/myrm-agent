"""Unit tests for the Interactor's pre-action liveness check and URL change fast-fail."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError
from myrm_agent_harness.toolkits.browser.snapshot.aria_types import RefInfo
from tests.toolkits.browser._interactor_factory import make_interactor


@pytest.mark.asyncio
async def test_interactor_fast_fails_when_stale_and_url_navigated() -> None:
    page = MagicMock()
    page.url = "https://example.com/checkout"
    # The element the ref named left the document with the navigation: the wait for it to be attached times out.
    locator = MagicMock()
    locator.wait_for = AsyncMock(side_effect=Exception("Timeout 800ms: element detached"))
    page.locator.return_value = locator
    interactor = make_interactor(
        page,
        {"e1": RefInfo(role="button", name="Submit Order")},
        last_snapshot_url="https://example.com/cart",
    )

    with pytest.raises(RefNotFoundError) as exc_info:
        await interactor.interact(action="click", ref="e1")

    err_msg = str(exc_info.value)
    assert "Ref not found: e1" in err_msg
    assert "Page has navigated from https://example.com/cart to https://example.com/checkout" in err_msg
