"""navigate(): private targets, remembered engines, proxy failures, CAPTCHAs and goal checks around the page load."""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.captcha import CaptchaCoordinator
from myrm_agent_harness.toolkits.browser.captcha.protocols import CaptchaHandleResult
from myrm_agent_harness.toolkits.browser.exceptions import BrowserLaunchError
from myrm_agent_harness.toolkits.browser.navigation import Navigator
from myrm_agent_harness.toolkits.browser.pool import ContextType, engine_affinity
from myrm_agent_harness.toolkits.browser.pool.config import BrowserEngine
from myrm_agent_harness.toolkits.browser.pool.extension_bridge import ExtensionTab
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session import browser_session_navigation_mixin as navigation
from myrm_agent_harness.utils.errors import ToolError
from tests.toolkits.browser._browser_session_fakes import _FakePool

_URL = "https://example.com/cart"


class _Affinity:
    """The engine each domain is remembered to need; it records what the session forgets."""

    def __init__(self) -> None:
        self.remembered: BrowserEngine | None = None
        self.cleared: list[str] = []

    def get(self, domain: str) -> BrowserEngine | None:
        return self.remembered

    def clear(self, domain: str) -> None:
        self.cleared.append(domain)

    def record(self, domain: str, engine: BrowserEngine) -> None:
        return None


@pytest.fixture(autouse=True)
def affinity(monkeypatch: pytest.MonkeyPatch) -> _Affinity:
    store = _Affinity()
    monkeypatch.setattr(engine_affinity, "get_engine_affinity_store", lambda: store)
    return store


def _session(
    pool: _FakePool | None = None,
    *,
    allow_private_networks: bool = True,
    context_key: str | None = None,
    extension_bridge: MagicMock | None = None,
) -> BrowserSession:
    return BrowserSession(
        pool or _FakePool(),
        ContextType.AGENT,
        context_key=context_key,
        extension_bridge=extension_bridge,
        allow_private_networks=allow_private_networks,
    )


def _challenged_session() -> BrowserSession:
    session = _session()
    session._captcha_coordinator = MagicMock(spec=CaptchaCoordinator)
    return session


class TestSessionState:
    async def test_navigate_opens_a_tab_when_the_session_has_none(self) -> None:
        session = _session()

        result = await session.navigate(_URL)

        assert result.startswith("Navigated to https://example.com/cart")
        assert len(session.list_tabs()) == 1

    async def test_a_challenge_remembered_for_longer_than_its_ttl_is_forgotten(self) -> None:
        session = _session()
        session._terminal_challenges["example.com"] = time.monotonic() - session._TERMINAL_CHALLENGE_TTL_S - 1

        result = await session.navigate(_URL)

        assert result.startswith("Navigated to")
        assert session._terminal_challenges == {}


class TestPrivateTargets:
    async def test_a_private_url_is_opened_through_the_extension_when_the_session_may_not_reach_it(self) -> None:
        tab = ExtensionTab(tab_id=3, url="http://127.0.0.1:8080/", title="Dev", domain="127.0.0.1", active=False)
        bridge = MagicMock()
        bridge.is_connected.return_value = True
        bridge.navigate_to_url = AsyncMock(return_value=tab)
        session = _session(allow_private_networks=False, extension_bridge=bridge)

        result = await session.navigate("http://127.0.0.1:8080/")

        assert result == "Navigated to http://127.0.0.1:8080/ (title=Dev) [via extension bridge — private network]"
        assert session._tab_controller.get_active_page().url == "about:blank"


class TestRememberedEngine:
    @pytest.mark.parametrize("failure", [BrowserLaunchError("cannot launch"), RuntimeError("pool exhausted")])
    async def test_an_engine_that_cannot_be_applied_is_forgotten_and_the_failure_is_raised(
        self, affinity: _Affinity, failure: Exception
    ) -> None:
        affinity.remembered = BrowserEngine.CHROMIUM_PATCHRIGHT
        session = _session()

        with (
            patch.object(session, "restart", AsyncMock(side_effect=failure)),
            pytest.raises(type(failure), match=str(failure)),
        ):
            await session.navigate(_URL)

        assert affinity.cleared == ["example.com"]


class _ProxiedPool(_FakePool):
    def __init__(self, proxy_pool: SimpleNamespace) -> None:
        super().__init__()
        self._proxy_pool = proxy_pool


class TestProxyFailure:
    @pytest.mark.parametrize("handler", ["report_failure", "release_session"])
    async def test_a_proxy_failure_quarantines_the_proxy_and_retries_on_a_restarted_session(self, handler: str) -> None:
        """A proxy pool that can report failures is told of it; one that can only release sessions releases it."""
        pool = _ProxiedPool(SimpleNamespace(**{handler: MagicMock()}))
        session = _session(pool, context_key="ctx-1")
        goto = AsyncMock(side_effect=[RuntimeError("net::ERR_PROXY_CONNECTION_FAILED"), ("Example", _URL, 200)])

        with patch.object(Navigator, "goto", goto), patch.object(session, "restart", AsyncMock()) as restart:
            result = await session.navigate(_URL)

        getattr(pool._proxy_pool, handler).assert_called_once_with("ctx-1")
        restart.assert_awaited_once_with(restore_url=False)
        assert result.startswith(f"Navigated to {_URL} (status=200, title=Example)")


class TestGoalCheck:
    async def test_the_page_is_checked_against_the_goal_with_a_screenshot_taken_before_the_load(self) -> None:
        session = _session()
        session._vision_verifier = MagicMock(verify_action=AsyncMock(return_value=(True, "Goal reached: cart is open")))

        result = await session.navigate(_URL, verify_goal="the cart is open")

        assert result.count("Goal reached: cart is open") == 1
        checked = session._vision_verifier.verify_action.await_args.kwargs
        assert checked["verify_goal"] == "the cart is open"
        assert isinstance(checked["baseline_screenshot"], bytes)

    async def test_a_baseline_that_cannot_be_taken_skips_the_check_and_still_navigates(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        session = _session()
        await session.new_tab()
        session._tab_controller.get_active_page().screenshot = AsyncMock(side_effect=RuntimeError("page crashed"))
        session._vision_verifier = MagicMock(verify_action=AsyncMock())

        with caplog.at_level(logging.WARNING, logger=navigation.logger.name):
            result = await session.navigate(_URL, verify_goal="the cart is open")

        assert result.startswith("Navigated to https://example.com/cart")
        session._vision_verifier.verify_action.assert_not_awaited()
        assert "Failed to take baseline screenshot for navigation verification: page crashed" in caplog.text


class TestCaptcha:
    async def test_a_solved_challenge_is_reported_with_the_page_that_followed(self) -> None:
        session = _challenged_session()
        solved = CaptchaHandleResult(success=True, challenge_type="turnstile", message="CAPTCHA solved: turnstile")

        with patch.object(session, "_handle_captcha_if_detected", AsyncMock(return_value=solved)):
            result = await session.navigate(_URL)

        assert "CAPTCHA solved: turnstile" in result
        assert "title=Example" in result

    async def test_a_camoufox_upgrade_that_cannot_launch_is_reported_and_the_engine_hint_forgotten(
        self, affinity: _Affinity
    ) -> None:
        session = _challenged_session()
        unsolved = CaptchaHandleResult(success=False, challenge_type="turnstile")

        with (
            patch.object(session, "_handle_captcha_if_detected", AsyncMock(return_value=unsolved)),
            patch.object(session, "restart", AsyncMock(side_effect=BrowserLaunchError("camoufox missing"))),
            pytest.raises(ToolError) as caught,
        ):
            await session.navigate(_URL)

        assert caught.value.error_code == "BROWSER_CAMOUFOX_UNAVAILABLE"
        assert affinity.cleared == ["example.com"]

    async def test_an_upgrade_that_fails_for_another_reason_is_raised_as_it_is(self, affinity: _Affinity) -> None:
        session = _challenged_session()
        unsolved = CaptchaHandleResult(success=False, challenge_type="turnstile")

        with (
            patch.object(session, "_handle_captcha_if_detected", AsyncMock(return_value=unsolved)),
            patch.object(session, "restart", AsyncMock(side_effect=RuntimeError("pool exhausted"))),
            pytest.raises(RuntimeError, match="pool exhausted"),
        ):
            await session.navigate(_URL)

        assert affinity.cleared == ["example.com"]
