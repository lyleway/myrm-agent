"""A unit test gets the same answers to its lookups on a machine with a fake-IP resolver and on one without DNS.

[INPUT]
- core.security.guards.ssrf::async_validate_url_for_ssrf (POS: the guard that refuses a URL whose host does not resolve)
- tests.support.honest_resolver (POS: the plugin under test)
- tests.support.chromium_installer_plan::installer_download_urls (POS: where the real installer would download from)

[OUTPUT]
- test_a_reserved_name_does_not_resolve: the suffixes RFC 6761 reserves fail with ``EAI_NONAME``, however they are spelled
- test_a_public_name_the_tests_use_resolves_to_one_public_address: the pinned names, however they are spelled
- TestThePinnedAnswerHasTheShapeOfARealOne: socket kinds, ports, keyword arguments, IPv6 and service names
- test_an_address_literal_and_localhost_are_answered_as_before: they need no network
- test_any_other_name_fails_as_it_does_offline: a unit test never asks the real DNS
- test_the_ssrf_guard_*: the effect on the code under test, and what the pin prevents on a machine without DNS
- test_a_test_that_uses_the_real_network_keeps_the_real_answers: every name but a reserved one is answered as before
- test_every_test_runs_inside_the_honest_resolver: the plugin is registered and its fixture wraps the resolver of every test
- test_a_unit_test_downloads_a_browser_from_a_closed_host, test_a_test_that_uses_the_real_network_keeps_its_download_host:
  the installer's download host, which a developer's own mirror cannot change for a unit test and the real-network tests keep
- test_nothing_listens_on_the_closed_host, test_the_installer_plans_every_download_from_the_closed_host: the host is
  closed on this machine, and the real installer composes every download URL from it

[POS]
Pins ``_honest_resolver`` against a resolver in fake-IP mode (``_answers_every_name``, which answers every name with
one address), the machine on which a test of ``FetchEngine`` against ``blocked.example`` passed without any stub
while the CI runner failed it, and against a machine without DNS (``_resolves_nothing``), on which 49 unit tests of
``web_fetch`` and the browser toolkit that look up ``example.com`` failed.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from urllib.parse import urlsplit

import pytest

from myrm_agent_harness.core.security.guards.ssrf import async_validate_url_for_ssrf
from tests.support import honest_resolver as plugin
from tests.support.chromium_installer_plan import installer_download_urls
from tests.support.honest_resolver import (
    OFFLINE_DOWNLOAD_HOST,
    PUBLIC_TEST_ADDRESS,
    PUBLIC_TEST_NAMES,
    honest_resolver,
)

_AddressInfo = tuple[int, int, int, str, tuple[str, int]]

# What a fake-IP resolver hands out for every name: an address from the benchmarking range.
_ANSWER: list[_AddressInfo] = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.7", 443))]


def _answers_every_name(host: object, *args: object, **kwargs: object) -> list[_AddressInfo]:
    return _ANSWER


def _resolves_nothing(
    host: object, *args: object, **kwargs: object
) -> list[tuple[int, int, int, str, tuple[str, int]]]:
    raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")


@pytest.fixture
def resolver_in_fake_ip_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _answers_every_name)


@pytest.fixture
def resolver_without_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _resolves_nothing)


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
@pytest.mark.parametrize(
    "name",
    [
        "blocked.example",
        "a.b.example",
        "host.invalid",
        "svc.test",
        "BLOCKED.EXAMPLE",
        "blocked.example.",
        b"blocked.example",
    ],
)
def test_a_reserved_name_does_not_resolve(name: bytes | str) -> None:
    with honest_resolver(), pytest.raises(socket.gaierror) as caught:
        socket.getaddrinfo(name, 443)

    assert caught.value.errno == socket.EAI_NONAME


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
@pytest.mark.parametrize("name", [*sorted(PUBLIC_TEST_NAMES), "EXAMPLE.COM", "example.com.", b"example.com"])
def test_a_public_name_the_tests_use_resolves_to_one_public_address(name: bytes | str) -> None:
    with honest_resolver():
        answers = socket.getaddrinfo(name, 443)

    assert {answer[4] for answer in answers} == {(PUBLIC_TEST_ADDRESS, 443)}
    assert ipaddress.ip_address(PUBLIC_TEST_ADDRESS).is_global


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
class TestThePinnedAnswerHasTheShapeOfARealOne:
    def test_a_lookup_without_a_socket_type_answers_each_kind(self) -> None:
        with honest_resolver():
            answers = socket.getaddrinfo("example.com", 443)

        assert [(answer[1], answer[2]) for answer in answers] == [
            (socket.SOCK_STREAM, 6),
            (socket.SOCK_DGRAM, 17),
            (socket.SOCK_RAW, 0),
        ]
        assert {answer[0] for answer in answers} == {socket.AF_INET}

    def test_arguments_given_by_keyword_are_honoured(self) -> None:
        with honest_resolver():
            answers = socket.getaddrinfo(
                "example.com", "8080", family=socket.AF_INET, type=socket.SOCK_STREAM, proto=6, flags=0
            )

        assert answers == [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_TEST_ADDRESS, 8080))]

    def test_a_lookup_without_a_port_answers_port_zero(self) -> None:
        with honest_resolver():
            answers = socket.getaddrinfo("example.com", None)

        assert {answer[4] for answer in answers} == {(PUBLIC_TEST_ADDRESS, 0)}

    def test_a_name_with_no_ipv6_address_fails_an_ipv6_lookup(self) -> None:
        with honest_resolver(), pytest.raises(socket.gaierror) as caught:
            socket.getaddrinfo("example.com", 443, socket.AF_INET6)

        assert caught.value.errno == socket.EAI_NONAME

    def test_a_service_name_is_refused_rather_than_answered_with_a_wrong_port(self) -> None:
        with honest_resolver(), pytest.raises(socket.gaierror) as caught:
            socket.getaddrinfo("example.com", "https")

        assert caught.value.errno == socket.EAI_SERVICE


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
@pytest.mark.parametrize(
    "name",
    ["localhost", "LOCALHOST.", "127.0.0.1", "::1", "fe80::1%lo0", "127.1", "0x7f.1", "2130706433", None],
)
def test_an_address_literal_and_localhost_are_answered_as_before(name: str | None) -> None:
    with honest_resolver():
        assert socket.getaddrinfo(name, 443) == _ANSWER


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
@pytest.mark.parametrize(
    "name", ["test.example.com", "api.invalid.org", "attest.net", "notexample", "www.example.com", "github.com"]
)
def test_any_other_name_fails_as_it_does_offline(name: str) -> None:
    with honest_resolver(), pytest.raises(socket.gaierror) as caught:
        socket.getaddrinfo(name, 443)

    assert caught.value.errno == socket.EAI_NONAME
    assert repr(name) in str(caught.value)


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
async def test_the_event_loop_lookup_fails_the_same_way() -> None:
    with honest_resolver(), pytest.raises(socket.gaierror):
        await asyncio.get_running_loop().getaddrinfo("blocked.example", 443)


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
async def test_the_event_loop_lookup_answers_a_pinned_name() -> None:
    with honest_resolver():
        answers = await asyncio.get_running_loop().getaddrinfo("example.com", 443, type=socket.SOCK_STREAM)

    assert [answer[4] for answer in answers] == [(PUBLIC_TEST_ADDRESS, 443)]


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
async def test_the_ssrf_guard_refuses_a_reserved_name() -> None:
    with honest_resolver():
        result = await async_validate_url_for_ssrf("https://blocked.example/a")

    assert not result.safe
    assert result.error is not None
    assert "DNS resolution failed" in result.error


@pytest.mark.usefixtures("resolver_without_dns")
async def test_the_ssrf_guard_accepts_a_pinned_name_on_a_machine_without_dns() -> None:
    with honest_resolver():
        result = await async_validate_url_for_ssrf("https://example.com/a")

    assert result.safe, result.error


@pytest.mark.usefixtures("resolver_without_dns")
async def test_a_machine_without_dns_makes_the_guard_refuse_a_public_name_that_is_not_pinned() -> None:
    with honest_resolver(real_network=True):
        result = await async_validate_url_for_ssrf("https://example.com/a")

    assert not result.safe
    assert result.error is not None
    assert "DNS resolution failed" in result.error


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
@pytest.mark.parametrize("name", ["example.com", "github.com", "localhost"])
def test_a_test_that_uses_the_real_network_keeps_the_real_answers(name: str) -> None:
    with honest_resolver(real_network=True):
        assert socket.getaddrinfo(name, 443) == _ANSWER


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
def test_a_test_that_uses_the_real_network_still_gets_no_answer_for_a_reserved_name() -> None:
    with honest_resolver(real_network=True), pytest.raises(socket.gaierror):
        socket.getaddrinfo("blocked.example", 443)


class _Node:
    def __init__(self, *marks: str) -> None:
        self._marks = marks

    def get_closest_marker(self, name: str) -> object | None:
        return object() if name in self._marks else None


@pytest.mark.parametrize(
    ("marks", "real_network"),
    [((), False), (("slow",), False), (("integration",), True), (("e2e",), True), (("performance",), True)],
)
def test_a_test_marked_for_the_real_network_is_told_apart(marks: tuple[str, ...], real_network: bool) -> None:
    assert plugin.uses_real_network(_Node(*marks)) is real_network


@pytest.mark.usefixtures("resolver_in_fake_ip_mode")
def test_a_test_stubs_the_resolver_inside_the_block_and_the_block_restores_it() -> None:
    with honest_resolver():
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(socket, "getaddrinfo", _answers_every_name)
            assert socket.getaddrinfo("blocked.example", 443) == _ANSWER

        with pytest.raises(socket.gaierror):
            socket.getaddrinfo("blocked.example", 443)

    assert socket.getaddrinfo("blocked.example", 443) == _ANSWER


def test_every_test_runs_inside_the_honest_resolver() -> None:
    assert socket.getaddrinfo.__module__ == plugin.__name__


def test_a_unit_test_downloads_a_browser_from_a_closed_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLAYWRIGHT_DOWNLOAD_HOST", "https://mirror.example")  # a developer's own mirror

    with honest_resolver():
        assert os.environ["PLAYWRIGHT_DOWNLOAD_HOST"] == OFFLINE_DOWNLOAD_HOST

    assert os.environ["PLAYWRIGHT_DOWNLOAD_HOST"] == "https://mirror.example"


def test_a_test_that_uses_the_real_network_keeps_its_download_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLAYWRIGHT_DOWNLOAD_HOST", "https://mirror.example")
    with honest_resolver(real_network=True):
        assert os.environ["PLAYWRIGHT_DOWNLOAD_HOST"] == "https://mirror.example"

    monkeypatch.delenv("PLAYWRIGHT_DOWNLOAD_HOST")
    with honest_resolver(real_network=True):
        assert "PLAYWRIGHT_DOWNLOAD_HOST" not in os.environ


def test_nothing_listens_on_the_closed_host() -> None:
    closed = urlsplit(OFFLINE_DOWNLOAD_HOST)
    assert closed.hostname is not None and closed.port is not None

    with pytest.raises(ConnectionRefusedError), socket.create_connection((closed.hostname, closed.port), timeout=5):
        pass


def test_the_installer_plans_every_download_from_the_closed_host() -> None:
    pytest.importorskip("patchright")

    urls = installer_download_urls(os.environ)

    assert urls
    assert all(url.startswith(f"{OFFLINE_DOWNLOAD_HOST}/") for url in urls), urls
