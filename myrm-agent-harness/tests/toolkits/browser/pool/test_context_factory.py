"""Unit tests for the options ContextFactory builds.

Validates that Accept-Language headers are correctly derived from locale
settings, that module-level constants are never mutated (shallow copy safety),
that a context refuses downloads unless its owner asks for them, that every
context except one in the user's own browser verifies certificates unless the
operator opted out or its owner asks otherwise, that a context in the user's
own browser (through the extension) asks for no override, that the page scripts
of a context are registered as init scripts, and that a browser unaware of a permission still opens the context.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType, EmulationConfig, RoundRobinProxyPool
from myrm_agent_harness.toolkits.browser.pool import context_factory as context_factory_module
from myrm_agent_harness.toolkits.browser.pool.context_factory import (
    _DEFAULT_CONTEXT_OPTIONS,
    ContextFactory,
    _sync_accept_language,
)
from myrm_agent_harness.toolkits.browser.pool.stealth import get_stealth_script
from myrm_agent_harness.toolkits.browser.spa_tracker import get_spa_tracker_script


class TestDownloadDefault:
    """The browser's own default saves every download a page starts and holds it until the context closes."""

    @pytest.mark.parametrize("context_type", [context_type.value for context_type in ContextType])
    def test_a_context_refuses_downloads_by_default(self, context_type: str) -> None:
        options = ContextFactory()._build_context_options(context_type, None, None)

        assert options["accept_downloads"] is False

    def test_the_owner_of_a_context_can_ask_for_downloads(self) -> None:
        options = ContextFactory()._build_context_options(ContextType.AGENT.value, None, {"accept_downloads": True})

        assert options["accept_downloads"] is True


class TestCertificateDefault:
    """Every context except one in the user's own browser refuses a page whose certificate the browser would refuse, unless asked not to."""

    @pytest.mark.parametrize("context_type", [context_type.value for context_type in ContextType])
    def test_a_context_verifies_certificates_by_default(self, context_type: str) -> None:
        options = ContextFactory()._build_context_options(context_type, None, None)

        assert options["ignore_https_errors"] is False

    @pytest.mark.parametrize("context_type", [context_type.value for context_type in ContextType])
    def test_the_operator_can_opt_out_of_verification_for_every_kind_of_context(self, context_type: str) -> None:
        options = ContextFactory(ignore_https_errors=True)._build_context_options(context_type, None, None)

        assert options["ignore_https_errors"] is True

    def test_the_owner_of_a_context_can_ask_to_ignore_certificate_errors(self) -> None:
        options = ContextFactory()._build_context_options(ContextType.CRAWL.value, None, {"ignore_https_errors": True})

        assert options["ignore_https_errors"] is True

    def test_the_owner_of_a_context_can_ask_to_verify_whatever_the_operator_chose(self) -> None:
        options = ContextFactory(ignore_https_errors=True)._build_context_options(
            ContextType.CRAWL.value, None, {"ignore_https_errors": False}
        )

        assert options["ignore_https_errors"] is False

    @pytest.mark.parametrize(("opted_out", "expected"), [(False, False), (True, True)])
    async def test_the_choice_reaches_the_browser_when_it_creates_the_context(
        self, opted_out: bool, expected: bool
    ) -> None:
        context = MagicMock()
        context.add_init_script = AsyncMock()
        browser = MagicMock()
        browser.new_context = AsyncMock(return_value=context)

        await ContextFactory(ignore_https_errors=opted_out).create_context(browser, ContextType.AGENT.value)

        assert browser.new_context.await_args.kwargs["ignore_https_errors"] is expected


class TestExtensionAttachedContext:
    """The extension's debugger refuses some overrides and the rest would change the user's own tab."""

    @staticmethod
    def _factory_that_would_override_everything() -> ContextFactory:
        return ContextFactory(
            proxy_pool=RoundRobinProxyPool.from_urls(["http://127.0.0.1:8080"]),
            default_emulation=EmulationConfig(
                locale="ja-JP", timezone="Asia/Tokyo", viewport=(390, 844), user_agent="Mozilla/5.0 (iPhone)"
            ),
            ignore_https_errors=True,
        )

    @pytest.mark.parametrize("context_type", [context_type.value for context_type in ContextType])
    def test_it_asks_for_no_override_of_the_users_browser(self, context_type: str) -> None:
        options = self._factory_that_would_override_everything()._build_context_options(
            context_type, None, None, "key", extension_attached=True
        )

        assert options == {"no_viewport": True, "accept_downloads": False}

    def test_a_context_of_a_launched_browser_keeps_its_viewport_proxy_and_emulation(self) -> None:
        options = self._factory_that_would_override_everything()._build_context_options(
            ContextType.AGENT.value, None, None, "key"
        )

        assert {"viewport", "proxy", "locale", "timezone_id", "user_agent"} <= options.keys()

    def test_the_owner_of_the_context_can_still_ask_for_downloads(self) -> None:
        options = ContextFactory()._build_context_options(
            ContextType.AGENT.value, None, {"accept_downloads": True}, extension_attached=True
        )

        assert options == {"no_viewport": True, "accept_downloads": True}

    @pytest.mark.parametrize(("extension_attached", "stealth_injected"), [(True, False), (False, True)])
    async def test_stealth_scripts_are_never_injected_into_the_users_browser(
        self, monkeypatch: pytest.MonkeyPatch, extension_attached: bool, stealth_injected: bool
    ) -> None:
        apply_stealth = AsyncMock()
        monkeypatch.setattr(ContextFactory, "_apply_stealth", staticmethod(apply_stealth))
        context = MagicMock()
        context.add_init_script = AsyncMock()
        browser = MagicMock()
        browser.new_context = AsyncMock(return_value=context)

        await ContextFactory().create_context(browser, ContextType.STEALTH.value, extension_attached=extension_attached)

        assert apply_stealth.await_count == int(stealth_injected)


class TestPageScripts:
    """The scripts of a context are init scripts, which the browser delivers with its own document loads."""

    @pytest.mark.parametrize(
        ("context_type", "extension_attached", "stealth_registered"),
        [
            (ContextType.AGENT, False, False),
            (ContextType.STEALTH, False, True),
            (ContextType.STEALTH, True, False),
        ],
    )
    async def test_the_spa_tracker_is_registered_in_every_context_and_stealth_only_in_stealth_ones(
        self, context_type: ContextType, extension_attached: bool, stealth_registered: bool
    ) -> None:
        context = MagicMock()
        context.add_init_script = AsyncMock()
        browser = MagicMock()
        browser.new_context = AsyncMock(return_value=context)

        await ContextFactory().create_context(browser, context_type.value, extension_attached=extension_attached)

        expected = [get_spa_tracker_script(), *([get_stealth_script()] if stealth_registered else [])]
        assert [call.args[0] for call in context.add_init_script.await_args_list] == expected
        context.route.assert_not_called()


class TestUnknownPermission:
    """A browser that does not know a permission still opens the context, without that permission."""

    @staticmethod
    def _browser(*failures: Exception) -> MagicMock:
        context = MagicMock()
        context.add_init_script = AsyncMock()
        browser = MagicMock()
        browser.new_context = AsyncMock(side_effect=[*failures, context])
        return browser

    async def test_the_context_opens_without_the_permission_the_browser_does_not_know(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        browser = self._browser(Exception("Unknown permission: clipboard-read"))
        emulation = EmulationConfig(permissions=("clipboard-read", "clipboard-write", "geolocation"))

        with caplog.at_level(logging.WARNING, logger=context_factory_module.logger.name):
            await ContextFactory().create_context(browser, ContextType.AGENT.value, emulation=emulation)

        assert browser.new_context.await_count == 2
        assert browser.new_context.await_args.kwargs["permissions"] == ["geolocation"]
        assert "Browser doesn't support clipboard-read permission, retrying without it" in caplog.text

    async def test_any_other_failure_is_raised_as_it_is(self) -> None:
        browser = self._browser(RuntimeError("Browser has been closed"))

        with pytest.raises(RuntimeError, match="Browser has been closed"):
            await ContextFactory().create_context(browser, ContextType.AGENT.value)

        assert browser.new_context.await_count == 1


class TestSyncAcceptLanguage:
    """Tests for _sync_accept_language header alignment."""

    def test_region_locale_produces_two_values(self) -> None:
        ctx: dict[str, object] = {"extra_http_headers": {"Accept-Language": "old"}}
        _sync_accept_language(ctx, "ja-JP")
        headers = ctx["extra_http_headers"]
        assert isinstance(headers, dict)
        assert headers["Accept-Language"] == "ja-JP,ja;q=0.9"

    def test_bare_language_locale(self) -> None:
        ctx: dict[str, object] = {"extra_http_headers": {"Accept-Language": "old"}}
        _sync_accept_language(ctx, "en")
        headers = ctx["extra_http_headers"]
        assert isinstance(headers, dict)
        assert headers["Accept-Language"] == "en;q=1"

    def test_no_headers_key_is_noop(self) -> None:
        ctx: dict[str, object] = {"viewport": {"width": 1920}}
        _sync_accept_language(ctx, "ja-JP")
        assert "extra_http_headers" not in ctx

    def test_headers_not_dict_is_noop(self) -> None:
        ctx: dict[str, object] = {"extra_http_headers": "invalid"}
        _sync_accept_language(ctx, "ja-JP")
        assert ctx["extra_http_headers"] == "invalid"

    def test_does_not_mutate_module_constant(self) -> None:
        original_lang = None
        orig_headers = _DEFAULT_CONTEXT_OPTIONS.get("extra_http_headers")
        if isinstance(orig_headers, dict):
            original_lang = orig_headers.get("Accept-Language")

        ctx = dict(_DEFAULT_CONTEXT_OPTIONS)
        _sync_accept_language(ctx, "fr-FR")

        current_headers = _DEFAULT_CONTEXT_OPTIONS.get("extra_http_headers")
        assert isinstance(current_headers, dict)
        assert current_headers.get("Accept-Language") == original_lang

    def test_other_headers_preserved(self) -> None:
        ctx: dict[str, object] = {
            "extra_http_headers": {
                "Accept": "text/html",
                "Accept-Language": "old",
                "DNT": "1",
            }
        }
        _sync_accept_language(ctx, "de-DE")
        headers = ctx["extra_http_headers"]
        assert isinstance(headers, dict)
        assert headers["Accept"] == "text/html"
        assert headers["DNT"] == "1"
        assert headers["Accept-Language"] == "de-DE,de;q=0.9"

    @pytest.mark.parametrize(
        ("locale", "expected"),
        [
            ("zh-CN", "zh-CN,zh;q=0.9"),
            ("en-US", "en-US,en;q=0.9"),
            ("ko-KR", "ko-KR,ko;q=0.9"),
            ("pt-BR", "pt-BR,pt;q=0.9"),
        ],
    )
    def test_common_locales(self, locale: str, expected: str) -> None:
        ctx: dict[str, object] = {"extra_http_headers": {"Accept-Language": "old"}}
        _sync_accept_language(ctx, locale)
        headers = ctx["extra_http_headers"]
        assert isinstance(headers, dict)
        assert headers["Accept-Language"] == expected
