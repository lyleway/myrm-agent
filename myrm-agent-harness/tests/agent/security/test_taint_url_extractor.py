"""The URL taint label: where an external-network result came from, never with credentials, query or fragment."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.guards.taint_tracker import TaintLabel, TaintTracker
from myrm_agent_harness.core.security.tool_registry.taint_extractors import (
    sanitize_url_for_taint,
    taint_url_from_args,
)


class TestSanitizeUrlForTaint:
    def test_strips_query_and_fragment(self) -> None:
        assert sanitize_url_for_taint("https://example.com/a?token=secret#frag") == "https://example.com/a"

    def test_strips_credentials(self) -> None:
        assert sanitize_url_for_taint("https://deploy:hunter2@example.com:8443/a") == "https://example.com:8443/a"
        assert sanitize_url_for_taint("https://user:p@ss@example.com/a") == "https://example.com/a"

    def test_none_returns_none(self) -> None:
        assert sanitize_url_for_taint(None) is None

    def test_invalid_url_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _boom(_url: str) -> object:
            raise ValueError("parse fail")

        monkeypatch.setattr("urllib.parse.urlparse", _boom)
        assert sanitize_url_for_taint("https://example.com/x") == "invalid_or_redacted_url"


class TestTaintUrlFromArgs:
    def test_extracts_str_url(self) -> None:
        assert taint_url_from_args({"url": "https://example.com/a?token=secret#frag"}) == "https://example.com/a"

    def test_drops_non_str_and_missing_url(self) -> None:
        assert taint_url_from_args({"url": 12345}) is None
        assert taint_url_from_args({"u": "https://example.com"}) is None
        assert taint_url_from_args({}) is None

    def test_a_fetch_names_its_pages_in_urls(self) -> None:
        args = {"urls": ["https://a.example/x?t=1", "https://b.example/y#top"]}

        assert taint_url_from_args(args) == "https://a.example/x, https://b.example/y"

    def test_urls_sent_as_json_text_read_the_same(self) -> None:
        args = {"urls": '["https://a.example/x?t=1", "https://b.example/y"]'}

        assert taint_url_from_args(args) == "https://a.example/x, https://b.example/y"

    def test_url_and_urls_both_count(self) -> None:
        args = {"url": "https://a.example/x", "urls": ["https://b.example/y"]}

        assert taint_url_from_args(args) == "https://a.example/x, https://b.example/y"

    def test_a_page_named_twice_is_one_source(self) -> None:
        assert taint_url_from_args({"urls": ["https://a.example/x?a=1", "https://a.example/x?a=2"]}) == (
            "https://a.example/x"
        )

    def test_entries_that_are_not_text_are_dropped(self) -> None:
        assert taint_url_from_args({"urls": ["https://a.example/x", 7, None, "  "]}) == "https://a.example/x"

    def test_a_call_naming_no_page_has_no_label(self) -> None:
        assert taint_url_from_args({"urls": []}) is None

    def test_credentials_never_reach_the_label(self) -> None:
        args = {"urls": ["https://deploy:hunter2@a.example/x?t=1"]}

        assert taint_url_from_args(args) == "https://a.example/x"


class TestFetchTaintsTheSession:
    def test_the_fetched_pages_are_the_sources_of_the_taint(self) -> None:
        tracker = TaintTracker()
        tracker.record_tool_output("web_fetch_tool", {"urls": ["https://a.example/x?t=1", "https://b.example/y"]})

        conflict = tracker.check_sink("bash_code_execute_tool")

        assert conflict == {TaintLabel.EXTERNAL_NETWORK: {"https://a.example/x, https://b.example/y"}}

    def test_a_navigation_url_is_still_the_source(self) -> None:
        tracker = TaintTracker()
        tracker.record_tool_output("browser_navigate_tool", {"url": "https://a.example/x?t=1"})

        assert tracker.check_sink("file_write_tool") == {TaintLabel.EXTERNAL_NETWORK: {"https://a.example/x"}}
