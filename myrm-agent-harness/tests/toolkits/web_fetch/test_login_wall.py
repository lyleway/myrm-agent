"""A fetch that lands on a sign-in page is a wall; a page that merely mentions the word is not.

The judgement reads path segments of the requested and the landing address and nothing else. The landing addresses below
are the ones the real fetcher reported for the five sample sites that answer an anonymous request with a sign-in page;
the public corpus holds the pairs it reported for pages that are not walls.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.web_fetch.processing.login_wall import login_wall_segment
from tests.toolkits.web_fetch._login_wall_corpus import PUBLIC_PAGE_LANDINGS


@pytest.mark.parametrize(
    ("requested", "landing", "word"),
    [
        pytest.param("https://github.com/settings/profile", "https://github.com/login", "login", id="github"),
        pytest.param(
            "https://www.facebook.com/settings",
            "https://www.facebook.com/login.php",
            "login",
            id="facebook-script-suffix",
        ),
        pytest.param(
            "https://www.linkedin.com/feed/", "https://www.linkedin.com/uas/login", "login", id="linkedin-nested"
        ),
        pytest.param("https://www.zhihu.com/settings/profile", "https://www.zhihu.com/signin", "signin", id="zhihu"),
        pytest.param(
            "https://mail.google.com/",
            "https://accounts.google.com/v3/signin/identifier",
            "signin",
            id="gmail-other-host-middle-segment",
        ),
        pytest.param("https://a.test/me", "https://a.test/wp-login.php", "wp-login", id="wordpress"),
        pytest.param("https://a.test/me", "https://a.test/users/sign_in", "sign_in", id="underscore-spelling"),
        pytest.param(
            "https://a.test/me", "https://a.test/account/sign-in/", "sign-in", id="hyphen-spelling-trailing-slash"
        ),
        pytest.param("https://a.test/me", "https://a.test/log-in", "log-in", id="hyphenated-log-in"),
        pytest.param("https://a.test/me", "https://a.test/log_in", "log_in", id="underscored-log_in"),
        pytest.param("https://a.test/me", "https://a.test/Login", "login", id="upper-case"),
        pytest.param("https://a.test/me", "https://a.test//login//", "login", id="empty-segments-ignored"),
        pytest.param(
            "https://a.test/me", "https://a.test/login.ASPX?next=/me#top", "login", id="suffix-case-query-and-fragment"
        ),
        pytest.param("https://a.test/me", "https://a.test/signin.jsp", "signin", id="jsp-suffix"),
    ],
)
def test_a_landing_on_a_sign_in_page_names_the_word(requested: str, landing: str, word: str) -> None:
    assert login_wall_segment(requested, landing) == word


@pytest.mark.parametrize(
    "landing",
    [
        pytest.param("https://a.test/auth-for-agents", id="word-prefix-of-a-slug"),
        pytest.param("https://a.test/authors/x", id="author-listing"),
        pytest.param("https://a.test/sso-products", id="sso-product-page"),
        pytest.param("https://a.test/login.company", id="dot-company-is-not-a-script-suffix"),
        pytest.param("https://a.test/login.php.bak", id="only-the-last-suffix-counts"),
        pytest.param("https://a.test/login.php/help", id="script-suffix-only-on-the-last-segment"),
        pytest.param("https://a.test/blog/why-login-pages-fail", id="article-whose-slug-names-the-word"),
        pytest.param("https://a.test/signup", id="sign-up-is-not-a-wall"),
        pytest.param("https://a.test/register", id="register-is-not-a-wall"),
        pytest.param("https://a.test/profile?next=/login#/login", id="word-only-in-query-and-fragment"),
        pytest.param("https://login.a.test/home", id="word-only-in-the-host"),
        pytest.param(
            "https://login.microsoftonline.com/common/oauth2/v2.0/authorize", id="identity-provider-host-not-judged"
        ),
        pytest.param("https://a.test/", id="root-path"),
        pytest.param("https://a.test", id="empty-path"),
    ],
)
def test_a_landing_without_a_sign_in_segment_is_a_page(landing: str) -> None:
    assert login_wall_segment("https://a.test/me", landing) is None


def test_a_fetch_that_did_not_move_is_a_page() -> None:
    assert login_wall_segment("https://example.com/", "https://example.com/") is None


def test_no_public_page_is_taken_for_a_wall() -> None:
    # The size floor keeps the corpus from being thinned out until the check proves nothing.
    assert len(PUBLIC_PAGE_LANDINGS) >= 50
    mistaken = {pair: word for pair in PUBLIC_PAGE_LANDINGS if (word := login_wall_segment(*pair))}
    assert not mistaken


@pytest.mark.parametrize(
    ("requested", "landing"),
    [
        pytest.param("https://a.test/users/sign_in", "https://a.test/users/sign_in/", id="trailing-slash-redirect"),
        pytest.param("https://a.test/login", "https://a.test/login", id="request-is-the-sign-in-page"),
        pytest.param("https://a.test/login", "https://a.test/signin", id="sign-in-page-to-another-sign-in-page"),
        pytest.param(
            "https://a.test/login.php?next=/me", "https://a.test/home", id="sign-in-request-landing-elsewhere"
        ),
    ],
)
def test_a_request_that_already_names_a_sign_in_page_is_not_a_wall(requested: str, landing: str) -> None:
    assert login_wall_segment(requested, landing) is None
