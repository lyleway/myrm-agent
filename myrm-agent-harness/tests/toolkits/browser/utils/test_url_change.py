"""How a page URL moved between two observations: a navigation, a parameter change, an anchor, or nothing."""

from __future__ import annotations

from myrm_agent_harness.toolkits.browser.utils.url_change import classify_url_change


def test_path_change_is_a_navigation() -> None:
    change_type, last_norm, curr_norm = classify_url_change("https://example.com/page1", "https://example.com/page2")
    assert change_type == "path"
    assert last_norm == "https://example.com/page1"
    assert curr_norm == "https://example.com/page2"


def test_query_change_keeps_the_parameters_in_both_urls() -> None:
    change_type, last_norm, curr_norm = classify_url_change(
        "https://example.com/search?q=foo", "https://example.com/search?q=bar"
    )
    assert change_type == "query"
    assert "q=foo" in last_norm
    assert "q=bar" in curr_norm


def test_fragment_change_is_an_anchor_move() -> None:
    change_type, _, _ = classify_url_change("https://example.com/page#intro", "https://example.com/page#pricing")
    assert change_type == "hash"


def test_trailing_slash_is_the_same_page() -> None:
    change_type, _, _ = classify_url_change("https://example.com/page", "https://example.com/page/")
    assert change_type == "none"


def test_scheme_and_host_compare_case_insensitively() -> None:
    change_type, _, _ = classify_url_change("HTTPS://EXAMPLE.COM/page", "https://example.com/page")
    assert change_type == "none"


def test_identical_urls_come_back_untouched() -> None:
    url = "https://example.com/page?query=value#section"
    change_type, last_norm, curr_norm = classify_url_change(url, url)

    assert change_type == "none"
    assert last_norm == url
    assert curr_norm == url
