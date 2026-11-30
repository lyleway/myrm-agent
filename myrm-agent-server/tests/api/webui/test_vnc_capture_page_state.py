"""The takeover trace reads the page a person leaves behind through the harness snapshot, and never raises: a page that
cannot be read gives an empty state and a warning that names why."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError
from myrm_agent_harness.toolkits.browser.session import BrowserSession

from app.api.webui.vnc_routes import _capture_page_state

_TREE = '- button "Sign in" [ref=e5]'
_TIMED_OUT = "Locator.aria_snapshot: Timeout 3000ms exceeded."


def _session_on(page: SimpleNamespace | None) -> MagicMock:
    session = MagicMock(spec=BrowserSession)
    session._tab_controller = MagicMock()
    session._tab_controller.get_active_page.return_value = page
    return session


def _gateway_with(session: object | None) -> MagicMock:
    gateway = MagicMock()
    gateway.get_first_active_browser_session.return_value = session
    return gateway


@pytest.mark.asyncio
async def test_returns_the_tree_and_url_of_the_active_page() -> None:
    page = SimpleNamespace(url="https://example.com/login")
    capture = AsyncMock(return_value=SimpleNamespace(tree=_TREE))

    with (
        patch("app.services.agent.gateway.get_agent_gateway", return_value=_gateway_with(_session_on(page))),
        patch("myrm_agent_harness.toolkits.browser.snapshot.capture_page_snapshot", capture),
    ):
        tree, url = await _capture_page_state()

    assert (tree, url) == (_TREE, "https://example.com/login")
    # The wait the takeover and hand-back responses document (`_ARCH.md`, `BROWSER_SYSTEM.md`): 3 s, not the 10 s an
    # agent snapshot waits for an iframe that does not answer.
    capture.assert_awaited_once_with(
        page,
        scope="interactive",
        compact=True,
        include_iframes=False,
        max_tokens=1500,
        timeout_ms=3_000,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "session",
    [None, object(), MagicMock(spec=BrowserSession), _session_on(None)],
    ids=["no browser session", "not a browser session", "no tab controller", "no active page"],
)
async def test_nothing_to_capture_gives_empty_state(session: object | None) -> None:
    capture = AsyncMock()

    with (
        patch("app.services.agent.gateway.get_agent_gateway", return_value=_gateway_with(session)),
        patch("myrm_agent_harness.toolkits.browser.snapshot.capture_page_snapshot", capture),
    ):
        assert await _capture_page_state() == ("", "")

    capture.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (AriaAcquisitionError("Failed to acquire ARIA tree", cause=TimeoutError(_TIMED_OUT)), _TIMED_OUT),
        (RuntimeError("no gateway"), "no gateway"),
    ],
    ids=["a capture the browser gave up on", "a failure with no browser reason behind it"],
)
async def test_a_page_that_cannot_be_read_gives_empty_state_and_a_warning_with_the_reason(
    failure: Exception, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    page = SimpleNamespace(url="https://example.com/login")
    capture = AsyncMock(side_effect=failure)

    with (
        patch("app.services.agent.gateway.get_agent_gateway", return_value=_gateway_with(_session_on(page))),
        patch("myrm_agent_harness.toolkits.browser.snapshot.capture_page_snapshot", capture),
        caplog.at_level(logging.WARNING, logger="app.api.webui.vnc_routes"),
    ):
        assert await _capture_page_state() == ("", "")

    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.WARNING, f"Takeover trace skipped, page state not captured: {reason}")
    ]
    assert "example.com" not in caplog.text
