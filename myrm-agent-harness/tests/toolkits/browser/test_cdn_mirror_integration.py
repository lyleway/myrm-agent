"""Integration tests for CDN mirror fallback — real network, no mocks.

These tests verify that the CDN probe logic works correctly against the
real cdn.playwright.dev endpoint, and that the mirror the fallback names serves
every build the installer asks for. They require network access, so they run in
the integration selection and not in the unit run.
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.browser.pool.chromium_install import (
    _CDN_PROBE_URL,
    _CN_MIRROR_HOST,
    _get_install_env,
)
from tests.support.chromium_installer_plan import installer_download_urls

pytestmark = pytest.mark.integration


@pytest.mark.timeout(15)
class TestCdnProbeRealNetwork:
    """Real-network integration tests for _get_install_env()."""

    def test_real_cdn_probe_returns_valid_env(self) -> None:
        """Verify _get_install_env returns a usable env dict with real probe."""
        _clear_mirror_env()
        env = _get_install_env()

        assert isinstance(env, dict)
        assert "PATH" in env

        # Env must be passable to subprocess — all keys and values must be strings
        for k, v in env.items():
            assert isinstance(k, str), f"key {k!r} is not str"
            assert isinstance(v, str), f"value for {k!r} is not str"

    def test_real_cdn_probe_consistent_results(self) -> None:
        """Two consecutive calls should produce the same mirror decision."""
        _clear_mirror_env()
        env1 = _get_install_env()
        env2 = _get_install_env()

        has_mirror_1 = "PLAYWRIGHT_DOWNLOAD_HOST" in env1
        has_mirror_2 = "PLAYWRIGHT_DOWNLOAD_HOST" in env2
        assert has_mirror_1 == has_mirror_2, "Inconsistent CDN probe results"

    def test_user_env_override_respected_in_real_network(self) -> None:
        """User-set PLAYWRIGHT_DOWNLOAD_HOST should bypass real probe entirely."""
        custom_host = "https://my-custom-mirror.example.com"
        with patch.dict(os.environ, {"PLAYWRIGHT_DOWNLOAD_HOST": custom_host}):
            env = _get_install_env()
            assert env["PLAYWRIGHT_DOWNLOAD_HOST"] == custom_host
            assert "PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST" not in env

    def test_env_does_not_mutate_os_environ(self) -> None:
        """_get_install_env must not modify os.environ regardless of CDN state."""
        _clear_mirror_env()
        original_keys = set(os.environ.keys())
        _get_install_env()
        current_keys = set(os.environ.keys())
        assert "PLAYWRIGHT_DOWNLOAD_HOST" not in os.environ
        assert original_keys == current_keys, "os.environ was mutated"

    def test_mirror_urls_are_valid_https(self) -> None:
        """If mirror is set, URLs must be valid HTTPS endpoints."""
        _clear_mirror_env()
        env = _get_install_env()
        if "PLAYWRIGHT_DOWNLOAD_HOST" in env:
            assert env["PLAYWRIGHT_DOWNLOAD_HOST"].startswith("https://")
            assert "PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST" not in env

    def test_cdn_probe_url_is_https(self) -> None:
        """Sanity check: probe URL must be HTTPS."""
        assert _CDN_PROBE_URL.startswith("https://")

    def test_mirror_host_matches_expected(self) -> None:
        """Sanity check: mirror host constant is npmmirror."""
        assert "npmmirror" in _CN_MIRROR_HOST


@pytest.mark.timeout(120)
def test_the_mirror_serves_every_build_the_installer_asks_for() -> None:
    """A mirror fallback is only worth having if each download the installer plans under it exists there.

    The installer composes its own URLs (the Chromium build lives under ``builds/cft/<version>/`` today), so the layout
    is read from its dry run instead of copied here: a new patchright that moves a build fails this test.
    """
    pytest.importorskip("patchright")
    _clear_mirror_env()
    with patch("urllib.request.urlopen", side_effect=TimeoutError("CDN unreachable")):
        env = _get_install_env()
    assert env["PLAYWRIGHT_DOWNLOAD_HOST"] == _CN_MIRROR_HOST

    urls = installer_download_urls(env)

    assert urls
    statuses = {url: _head_status(url) for url in urls}
    assert not [url for url, status in statuses.items() if status == 404], f"the mirror has no build at: {statuses}"
    undecided = {url: status for url, status in statuses.items() if status != 200}
    if undecided:
        pytest.skip(f"the mirror refused this machine, which says nothing about its layout: {undecided}")


def _head_status(url: str) -> int:
    """The HTTP status a HEAD request gets for a URL of the installer's own plan.

    A mirror that cannot be reached at all skips the test: it says nothing about what the mirror serves.
    """
    request = urllib.request.Request(url, method="HEAD")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError as exc:
        pytest.skip(f"{url} is unreachable from this machine: {exc}")


def _clear_mirror_env() -> None:
    os.environ.pop("PLAYWRIGHT_DOWNLOAD_HOST", None)
    os.environ.pop("PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST", None)
