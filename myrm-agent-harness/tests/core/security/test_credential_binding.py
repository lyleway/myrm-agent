"""A saved credential's binding is spelled the way the browser and the desktop spell the place they report."""

import pytest

from myrm_agent_harness.core.security.credential_binding import (
    CredentialBinding,
    normalize_desktop_app_id,
    normalize_origin,
)


@pytest.mark.parametrize(
    ("typed", "origin"),
    [
        ("https://Bank.Example.com", "https://bank.example.com"),
        ("https://bank.example.com/", "https://bank.example.com"),
        ("  https://bank.example.com:443  ", "https://bank.example.com"),
        ("https://bank.example.com:8443", "https://bank.example.com:8443"),
        ("https://[2001:db8::1]:8443", "https://[2001:db8::1]:8443"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("http://127.0.0.1", "http://127.0.0.1"),
        ("http://[::1]:8080", "http://[::1]:8080"),
    ],
)
def test_a_typed_origin_is_stored_the_way_location_origin_spells_it(typed: str, origin: str) -> None:
    assert normalize_origin(typed) == origin


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "bank.example.com",
        "http://bank.example.com",
        "https://bank.example.com/login",
        "https://bank.example.com?next=/",
        "https://bank.example.com#top",
        "https://user:pw@bank.example.com",
        "https://*.example.com",
        "https://bank.example.com:99999",
        "https://bank exa mple.com",
        "https://b\u00fccher.example",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://bank.example.com\x00",
        "https://bank.example.com\x1b[0m",
        "https://bank\u200b.example.com",
        "https://bank\u202e.example.com",
    ],
)
def test_a_typed_origin_that_could_never_match_exactly_is_refused(typed: str) -> None:
    with pytest.raises(ValueError, match="origin must be"):
        normalize_origin(typed)


def test_an_origin_longer_than_the_stored_column_is_refused() -> None:
    with pytest.raises(ValueError, match="origin must be at most 255 characters"):
        normalize_origin(f"https://{'a' * 250}.example")


def test_the_refusal_does_not_quote_the_typed_origin() -> None:
    with pytest.raises(ValueError) as refused:
        normalize_origin("https://user:secret-token@bank.example.com/x")
    assert "secret-token" not in str(refused.value)


@pytest.mark.parametrize(
    ("typed", "app_id"),
    [
        ("  Com.Apple.Safari ", "com.apple.safari"),
        ("win:Chrome.exe", "win:chrome.exe"),
        ("linux:firefox", "linux:firefox"),
    ],
)
def test_a_desktop_app_id_is_compared_without_case_or_padding(typed: str, app_id: str) -> None:
    assert normalize_desktop_app_id(typed) == app_id


@pytest.mark.parametrize("typed", ["", "   ", "x" * 256, "bad\x00id"])
def test_a_desktop_app_id_that_cannot_name_an_app_is_refused(typed: str) -> None:
    with pytest.raises(ValueError, match="desktop app id"):
        normalize_desktop_app_id(typed)


def test_a_blank_place_leaves_the_binding_unbound() -> None:
    assert CredentialBinding.of(origin="  ", desktop_app_id=None) == CredentialBinding()


def test_of_canonicalizes_both_places() -> None:
    binding = CredentialBinding.of(origin="https://Bank.example.com/", desktop_app_id=" Com.Bank.App ")
    assert binding == CredentialBinding(origin="https://bank.example.com", desktop_app_id="com.bank.app")


def test_the_desktop_app_matches_case_insensitively_and_nothing_else() -> None:
    binding = CredentialBinding.of(origin=None, desktop_app_id="com.bank.app")
    assert binding.allows_desktop_app("Com.Bank.App")
    assert not binding.allows_desktop_app("com.bank.app.helper")
    assert not binding.allows_desktop_app("")


def test_an_unbound_place_never_allows_a_desktop_app() -> None:
    assert not CredentialBinding.of(origin="https://bank.example.com", desktop_app_id=None).allows_desktop_app(
        "com.bank.app"
    )
