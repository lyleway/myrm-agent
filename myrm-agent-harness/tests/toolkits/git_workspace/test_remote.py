"""Remote URLs: which transport each needs, what a person is shown, where a pull request is opened by hand.

[INPUT]
- toolkits.git_workspace.remote (POS: parse_remote_url / display_url / web_url / compare_url)

[OUTPUT]
- A table of the URL forms git accepts: the ones a push may use and the ones it must refuse, hosts that ssh would read
  as an option among them.

[POS]
Pure-function tests for ``remote``. The refusal list matters as much as the accepted one: the transport a URL needs
decides which door the network profile opens.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.git_workspace.remote import (
    RemoteLocation,
    compare_url,
    display_url,
    parse_remote_url,
    web_url,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/o/r.git", RemoteLocation("https", "github.com", "o/r")),
        ("https://github.com/o/r", RemoteLocation("https", "github.com", "o/r")),
        ("https://user:token@github.com/o/r.git", RemoteLocation("https", "github.com", "o/r")),
        ("https://git.example.com:8443/group/sub/r.git", RemoteLocation("https", "git.example.com", "group/sub/r")),
        ("ssh://git@github.com/o/r.git", RemoteLocation("ssh", "github.com", "o/r")),
        ("ssh://git@host.example:2222/o/r.git", RemoteLocation("ssh", "host.example", "o/r")),
        ("git@github.com:o/r.git", RemoteLocation("ssh", "github.com", "o/r")),
        ("host.example:srv/r.git", RemoteLocation("ssh", "host.example", "srv/r")),
        ("file:///srv/git/r.git", RemoteLocation("file", None, "/srv/git/r.git")),
        ("/srv/git/r.git", RemoteLocation("file", None, "/srv/git/r.git")),
        ("C:\\repos\\r.git", RemoteLocation("file", None, "C:\\repos\\r.git")),
        ("C:/repos/r.git", RemoteLocation("file", None, "C:/repos/r.git")),
        ("  https://github.com/o/r.git\n", RemoteLocation("https", "github.com", "o/r")),
    ],
)
def test_the_forms_a_push_may_use(url: str, expected: RemoteLocation) -> None:
    assert parse_remote_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://github.com/o/r.git",
        "git://github.com/o/r.git",
        "ftp://example.com/r.git",
        "ext::sh -c 'touch /tmp/pwned'",
        "fd::3",
        "testgit::whatever",
        "../r.git",
        "r.git",
        "-oProxyCommand=evil",
        "--upload-pack=evil",
        "-oProxyCommand=evil@host.example:srv/r.git",
        "--upload-pack=evil@host.example:srv/r.git",
        "ssh://",
        "file://host/share/r.git",
        "https://",
        "ssh://-oProxyCommand=evil/x",
        "ssh://git@-oProxyCommand=evil/x",
        "git@-oProxyCommand=evil:x",
        "https://-evil.example/o/r.git",
    ],
)
def test_the_forms_a_push_must_refuse(url: str) -> None:
    assert parse_remote_url(url) is None


def test_an_ipv6_host_is_not_mistaken_for_a_transport_helper() -> None:
    location = parse_remote_url("https://[::1]:8443/o/r.git")

    assert location is not None
    assert location.host == "::1"


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://user:secret@host.example/o/r.git", "https://host.example/o/r.git"),
        ("https://user:secret@host.example:8443/o/r.git", "https://host.example:8443/o/r.git"),
        ("https://token@host.example/o/r.git", "https://host.example/o/r.git"),
        ("https://host.example/o/r.git", "https://host.example/o/r.git"),
        ("git@github.com:o/r.git", "git@github.com:o/r.git"),
        ("/srv/git/r.git", "/srv/git/r.git"),
    ],
)
def test_credentials_in_a_url_are_never_displayed(url: str, shown: str) -> None:
    assert display_url(url) == shown
    assert "secret" not in display_url(url)


def test_the_web_page_of_a_hosted_remote_and_none_for_a_local_one() -> None:
    assert web_url(RemoteLocation("ssh", "github.com", "o/r")) == "https://github.com/o/r"
    assert web_url(RemoteLocation("file", None, "/srv/r.git")) is None


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("github.com", "https://github.com/o/r/compare/main...feature/x?expand=1"),
        ("bitbucket.org", "https://bitbucket.org/o/r/pull-requests/new?source=feature/x&dest=main"),
        (
            "gitlab.com",
            "https://gitlab.com/o/r/-/merge_requests/new"
            "?merge_request%5Bsource_branch%5D=feature/x&merge_request%5Btarget_branch%5D=main",
        ),
        ("git.internal.example", "https://git.internal.example/o/r"),
    ],
)
def test_the_link_to_open_a_pull_request_by_hand(host: str, expected: str) -> None:
    assert compare_url(RemoteLocation("https", host, "o/r"), "main", "feature/x") == expected


def test_a_branch_name_is_quoted_in_the_link() -> None:
    link = compare_url(RemoteLocation("https", "github.com", "o/r"), "main", "fix#1&x=y")

    assert link is not None
    assert "fix%231%26x%3Dy" in link


def test_a_local_remote_has_no_link() -> None:
    assert compare_url(RemoteLocation("file", None, "/srv/r.git"), "main", "x") is None
